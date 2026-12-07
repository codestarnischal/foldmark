// Rule approval (explicit consent), proposal review and the decision receipt.
import React, { useState } from "react";
import { Pressable, Text, View } from "react-native";
import { api, DraftFacts, Explained } from "../api";
import { useCommand, useLoad, useSession } from "../session";
import { color, font, space, TOUCH } from "../theme";
import {
  Art,
  Body,
  Button,
  Card,
  Columns,
  ErrorNote,
  Eyebrow,
  fmtParam,
  fmtTime,
  H2,
  Header,
  Loading,
  money,
  pct,
  Pill,
  Row,
  s,
  Screen,
  Title,
  useLayout,
} from "../ui";

type Approval = "REVIEW_FIRST" | "AUTOMATIC";

export function RuleApproval({ draft }: { draft: DraftFacts }) {
  const { token, back, changed, setTab } = useSession();
  const [choice, setChoice] = useState<Approval | null>(null);
  const cmd = useCommand();
  const prm = draft.draft.params as Record<string, string>;
  async function start() {
    const r = await cmd.run("consent", () => api.consent(token!, draft.draft_id, choice!));
    if (r) {
      changed();
      setTab("Agent");
    }
  }
  return (
    <Screen>
      <Header mode="Practice" onBack={back} nav />
      <Title display>Choose how it runs.</Title>
      <Columns
        divider
        left={
          <View>
            <Card tone="moss">
              <Body>
                If the US fund reaches {pct(prm.upper_band, 0)}, move the sample portfolio back toward {pct(prm.target_weight, 0)}{" "}
                by selling the US fund and buying the Canadian fund with the settled proceeds.
              </Body>
            </Card>
            <Row label="Rule version" value={`v${draft.draft.version}`} sub={draft.draft.base_version ? `replaces v${draft.draft.base_version}` : "new rule"} />
            {draft.diff.map((d) => (
              <Row key={d.field} label={d.field.replaceAll("_", " ")} value={fmtParam(d.field, d.to)} sub={d.from === null ? "new" : `was ${fmtParam(d.field, d.from)}`} />
            ))}
            <Row label="Mode" value="Practice" sub="Simulated money; no broker" />
            <Row label="Max per order" value={money(prm.max_order_value)} />
            <Row label="Review after" value={`${draft.draft.expires_after_days} days`} />
          </View>
        }
        right={
          <View>
            <H2>How should it act?</H2>
            <Option
              on={choice === "REVIEW_FIRST"}
              title="Show me first"
              sub="Review each proposed trade before it is simulated"
              onPress={() => setChoice("REVIEW_FIRST")}
            />
            <Option
              on={choice === "AUTOMATIC"}
              title="Run automatically in Practice"
              sub="Uses simulated money only; checks once per session"
              onPress={() => setChoice("AUTOMATIC")}
            />
            <Body muted>You can pause the agent or turn the rule off at any time.</Body>
            <Button label="Start practice rule" onPress={start} disabled={!choice} busy={cmd.busy === "consent"} hint="Records your consent to this exact rule version" />
            {cmd.error ? <ErrorNote error={cmd.error} /> : null}
          </View>
        }
      />
    </Screen>
  );
}

function Option({ on, title, sub, onPress }: { on: boolean; title: string; sub: string; onPress: () => void }) {
  return (
    <Pressable
      onPress={onPress}
      accessibilityRole="radio"
      aria-checked={on}
      accessibilityLabel={`${title}. ${sub}`}
      style={{ flexDirection: "row", alignItems: "center", minHeight: TOUCH + 12, borderBottomWidth: 1, borderBottomColor: color.rule }}
    >
      <View
        style={{
          width: 22,
          height: 22,
          borderRadius: 11,
          borderWidth: 2,
          borderColor: on ? color.moss : color.muted,
          alignItems: "center",
          justifyContent: "center",
          marginRight: space(3),
        }}
      >
        {on ? <View style={{ width: 12, height: 12, borderRadius: 6, backgroundColor: color.moss }} /> : null}
      </View>
      <View style={{ flex: 1 }}>
        <Text style={{ fontFamily: font.serif, fontSize: 18, color: color.ink }}>{title}</Text>
        <Text style={s.rowSub}>{sub}</Text>
      </View>
      <Text style={s.rowSub}>{on ? "Selected" : ""}</Text>
    </Pressable>
  );
}

export function ProposalReview({ id }: { id: string }) {
  const { token, back, go, changed, version } = useSession();
  const d = useLoad(() => api.decision(token!, id), [id, version]);
  const pf = useLoad(() => api.portfolio(token!), [version]);
  const cmd = useCommand();
  const [policy, setPolicy] = useState<string | null>(null);
  const L = useLayout();
  if (d.loading && !d.data) return <Screen><Header mode="Practice" onBack={back} nav /><Loading what="the proposal" /></Screen>;
  if (d.error) return <Screen><Header mode="Practice" onBack={back} nav /><ErrorNote error={d.error} onRetry={d.reload} /></Screen>;
  const x = d.data!;
  const rec = x.record;
  const plan = rec.plan!;
  const name = (iid: string) => pf.data?.instruments[iid]?.name ?? iid;
  async function approve() {
    const r = await cmd.run("approve", () => api.approve(token!, id));
    if (r) {
      changed();
      if (r.status === "BLOCKED") setPolicy(r.policy.map((p) => `${p[0]}: ${p[1]}`).join("\n"));
      else go({ name: "receipt", id });
    }
  }
  const actionable = x.status === "AWAITING_APPROVAL";
  return (
    <Screen>
      <Header mode="Practice" onBack={back} nav />
      <Title display={L.wide}>Review a practice rebalance</Title>
      <Columns
        divider
        ratio={[1.25, 1]}
        left={
          <View>
            <Card tone="biscuit">
              <Text style={[s.h3, { fontStyle: "italic" }]}>{name(plan.sell.instrument_id)}</Text>
              <Row label={`Sell ${plan.sell.quantity} at about ${plan.sell.ref_price} ${plan.sell.currency}`} value={money(plan.sell.est_value_cad)} sub="Estimate in CAD; the fill uses the next session's close" />
              <Row label={`Then buy ${name(plan.buy.instrument_id)}`} value="with settled proceeds" sub={`after T+1 settlement${plan.sell.currency !== plan.buy.currency ? " and conversion to " + plan.buy.currency : ""}`} />
              <Row label="Estimated costs" value={money(plan.est_costs_cad)} sub={`FX fee ${money(plan.est_costs_detail.fx_fee_cad)}`} />
            </Card>
            {/* Currency and cost preview: a small secondary illustration below the cost total. */}
            <Art name="trade-cost-globe" maxWidth={L.phone ? 240 : 280} />
            <H2>Why now?</H2>
            {rec.reasons.map((r) => (
              <Body key={r[0]}>
                {r[1]}
              </Body>
            ))}
          </View>
        }
        right={
          <View>
            <Row label="US share at decision" value={pct(rec.observed_weight)} sub={`Decided ${fmtTime(rec.as_of)}`} />
            {rec.proposal_expires_at ? <Row label="Proposal expires" value={fmtTime(rec.proposal_expires_at)} /> : null}
            <View style={{ marginTop: space(4) }}>
              <Eyebrow>Simulated order · status {x.status.replaceAll("_", " ").toLowerCase()}</Eyebrow>
            </View>
            {actionable ? (
              <Button label="Simulate rebalance" onPress={approve} busy={cmd.busy === "approve"} hint="Approves this exact proposal in Practice" />
            ) : (
              <Body>
                This proposal is {x.status.replaceAll("_", " ").toLowerCase()} and can't be approved. Use "Check now" on the
                Agent tab for a fresh one.
              </Body>
            )}
            <Button label="Keep watching" kind="link" onPress={back} />
            {policy ? (
              <View accessibilityRole="alert">
                <Text style={[s.h3, { color: color.ribbon }]}>Blocked by the Practice policy</Text>
                <Body>{policy}</Body>
              </View>
            ) : null}
            {cmd.error ? <ErrorNote error={cmd.error} /> : null}
          </View>
        }
      />
    </Screen>
  );
}

export function Receipt({ id }: { id: string }) {
  const { token, back, version, setTab, changed } = useSession();
  const d = useLoad(() => api.decision(token!, id), [id, version]);
  const pf = useLoad(() => api.portfolio(token!), [version]);
  const cmd = useCommand();
  const L = useLayout();
  if (d.loading && !d.data) return <Screen><Header mode="Practice" onBack={back} nav /><Loading what="the receipt" /></Screen>;
  if (d.error) return <Screen><Header mode="Practice" onBack={back} nav /><ErrorNote error={d.error} onRetry={d.reload} /></Screen>;
  const x: Explained = d.data!;
  const ex = x.execution;
  const name = (iid: string) => pf.data?.instruments[iid]?.name ?? iid;
  const nowUs = pf.data?.valuation.positions.find((p) => p.instrument_id === "syn:us-broad")?.weight;
  const done = ex.plan_status === "COMPLETED";
  const title =
    x.record.action !== "REBALANCE"
      ? "Why it held."
      : done
        ? "Your practice rebalance."
        : x.status === "BLOCKED"
          ? "Blocked before any order."
          : ex.plan_status === "FAILED"
            ? "The rebalance stopped."
            : "Rebalance in progress.";
  return (
    <Screen>
      <Header mode="Practice" onBack={back} nav />
      <Title display={L.wide}>{title}</Title>
      <Columns
        divider
        ratio={[1.1, 1]}
        left={
          <View>
      {x.record.action === "REBALANCE" ? (
        <Card tone="biscuit">
          <Text style={[s.h3, { fontStyle: "italic" }]}>US fund share</Text>
          {done ? (
            <Text style={[s.big, { color: color.plum, fontSize: 32 }]} accessibilityLabel={`From ${pct(x.record.observed_weight)} to ${pct(nowUs)}`}>
              {pct(x.record.observed_weight)} → {nowUs ? pct(nowUs) : "…"}
            </Text>
          ) : (
            <Text style={[s.big, { color: color.plum, fontSize: 32 }]}>{pct(x.record.observed_weight)}</Text>
          )}
          <Text style={s.rowSub}>{done ? "at the decision → now" : `at the decision; target ${pct(x.record.inputs?.target_weight, 0)}`}</Text>
          {ex.orders.flatMap((o) =>
            (o.fills ?? []).map((f) => (
              <Row
                key={f.fill_id}
                label={`${o.side === "SELL" ? "Sold" : "Bought"} · ${name(o.instrument_id)}`}
                value={money(f.value, o.currency)}
                sub={`${f.quantity} @ ${f.price} · simulated fill ${fmtTime(f.event_observed_at)}`}
              />
            )),
          )}
          {ex.fx.map((f, i) => (
            <Row
              key={i}
              label={`Converted ${f.from_currency} → ${f.to_currency}`}
              value={money(f.to_amount, f.to_currency)}
              sub={`${money(f.from_amount, f.from_currency)} at ${f.rate} CAD per USD`}
            />
          ))}
          {ex.fx.length ? (
            <Row label="Simulated costs" value={money(ex.fx.reduce((a, f) => a + Number(f.fee), 0).toFixed(2), "CAD")} sub="Actual FX fee; spreads are inside fill prices" />
          ) : x.record.plan ? (
            <Row label="Estimated costs" value={money(x.record.plan.est_costs_cad)} sub="Estimate; actual costs appear after the simulated conversion" />
          ) : null}
          {ex.orders.length === 0 ? <Body muted>No simulated orders for this decision.</Body> : null}
          {ex.orders
            .filter((o) => !(o.fills && o.fills.length))
            .map((o) => (
              <Row key={o.order_id} label={`${o.side === "SELL" ? "Sell" : "Buy"} · ${name(o.instrument_id)}`} value={o.status.toLowerCase()} sub="waiting for the next simulated session" />
            ))}
          <Row label="Plan" value={(ex.plan_status ?? x.status).replaceAll("_", " ").toLowerCase()} />
          <Pill text={`No real orders sent · ${ex.broker}`} tone="moss" />
        </Card>
      ) : null}
          </View>
        }
        right={
          <View>
      <H2>What the engine saw</H2>
      <Text style={s.rowSub}>The stored decision record, verbatim</Text>
      <Text style={[s.body, { fontFamily: "monospace", fontSize: 13, lineHeight: 19 }]}>{x.text}</Text>
      {ex.policy_blocks.length ? (
        <Body>Blocked by policy: {ex.policy_blocks.flat().map((r) => r[0]).join(", ")}</Body>
      ) : null}
      <Button label="Ask about this decision" onPress={() => setTab("Ask")} />
      {pf.data && !pf.data.paused ? (
        <Button
          label="Pause agent"
          kind="link"
          onPress={async () => {
            if (await cmd.run("pause", () => api.pause(token!))) changed();
          }}
        />
      ) : null}
            {cmd.error ? <ErrorNote error={cmd.error} /> : null}
          </View>
        }
      />
    </Screen>
  );
}
