// Agent: the active rule, pause/resume, check now, proposals, simulated orders and the journal.
import React from "react";
import { Pressable, Text, View } from "react-native";
import { api, Order } from "../api";
import { useCommand, useLoad, useSession } from "../session";
import { color, space, TOUCH } from "../theme";
import {
  Body,
  Button,
  Card,
  Columns,
  ErrorNote,
  Eyebrow,
  fmtTime,
  H2,
  Loading,
  money,
  PausedBand,
  pct,
  Pill,
  Row,
  s,
  Title,
  useLayout,
} from "../ui";

export function Agent() {
  const { token, version, changed, go, setTab } = useSession();
  const pf = useLoad(() => api.portfolio(token!), [version]);
  const pr = useLoad(() => api.proposals(token!), [version]);
  const od = useLoad(() => api.orders(token!), [version]);
  const jr = useLoad(() => api.journal(token!), [version]);
  const cmd = useCommand();
  const L = useLayout(); // before any early return: hooks run in the same order every render
  if (pf.loading && !pf.data) return <Loading what="the agent" />;
  if (pf.error) return <ErrorNote error={pf.error} onRetry={pf.reload} />;
  const p = pf.data!;
  const rule = p.rules.find((r) => r.status === "ACTIVE");
  const name = (id: string) => p.instruments[id]?.name ?? id;

  async function act<T>(label: string, f: () => Promise<T>, after?: (r: T) => void) {
    const r = await cmd.run(label, f);
    if (r !== null) {
      changed();
      after?.(r);
    }
  }

  const status = (
    <View>
      <Eyebrow>{p.paused ? "Paused" : "Practice agent"}</Eyebrow>
      <Title display>{p.paused ? "Practice is paused." : rule ? "Practice is running." : "No rule yet."}</Title>
      <Body muted>Orders are simulated. Pausing blocks new orders; open orders are stopped at their next simulated step.</Body>
      {/* Phones: the plum band sits between the summary and the paused state, full width. */}
      {p.paused && !L.wide ? <PausedBand /> : null}
      {p.paused ? (
        <View accessibilityRole="summary">
          <Row label="New simulated orders" value="Blocked" />
          <Row label="Open simulated orders" value={String(p.open_orders.length)} sub="Stopped at their next simulated step" />
          <Row label="Rules" value="Not checked" sub="Until you resume" />
        </View>
      ) : null}
      {p.paused ? (
        <Button label="Resume agent" onPress={() => act("resume", () => api.resume(token!))} busy={cmd.busy === "resume"} />
      ) : (
        <Button
          label="Pause agent"
          kind="dark"
          onPress={() => act("pause", () => api.pause(token!))}
          busy={cmd.busy === "pause"}
          hint="Blocks new simulated orders"
        />
      )}
      {cmd.error ? <ErrorNote error={cmd.error} /> : null}
    </View>
  );

  const ruleSection = (
    <View>
      <H2>Rule</H2>
      {rule ? (
        <Card tone="moss">
          <Body>
            If the US fund rises above {pct(rule.upper_band, 0)}, move the sample portfolio back toward{" "}
            {pct(rule.target_weight, 0)}.
          </Body>
          <Row label="Version" value={`v${rule.version}`} />
          <Row label="How it runs" value={rule.approval === "AUTOMATIC" ? "Automatically in Practice" : "Show me first"} />
          <Button
            label="Check now"
            kind="secondary"
            onPress={() =>
              act("evaluate", () => api.evaluate(token!, rule.rule_id), (r) =>
                r.status === "AWAITING_APPROVAL"
                  ? go({ name: "proposal", id: r.decision.decision_id })
                  : go({ name: "receipt", id: r.decision.decision_id }),
              )
            }
            busy={cmd.busy === "evaluate"}
          />
          <Button label="Turn off this rule" kind="link" onPress={() => act("revoke", () => api.revoke(token!, rule.rule_id))} />
        </Card>
      ) : (
        <Card>
          <Body>Ask Foldmark to draft one, for example "Keep my US fund at 50% and rebalance above 55%".</Body>
          <Button label="Draft a rule in Ask" kind="secondary" onPress={() => setTab("Ask")} />
        </Card>
      )}
    </View>
  );

  const decisions = (
    <View>
      <H2>Decisions</H2>
      {pr.data && pr.data.proposals.length === 0 ? <Body muted>No decisions recorded yet.</Body> : null}
      {pr.data?.proposals.slice(0, 8).map((d) => (
        <Pressable
          key={d.decision_id}
          onPress={() => go(d.status === "AWAITING_APPROVAL" ? { name: "proposal", id: d.decision_id } : { name: "receipt", id: d.decision_id })}
          accessibilityRole="button"
          accessibilityLabel={`${d.action} decision ${fmtTime(d.as_of)}, ${d.status.replaceAll("_", " ")}. Open details.`}
          style={{ minHeight: TOUCH }}
        >
          <Row label={`${d.action.toLowerCase()} · ${fmtTime(d.as_of)}`} value={d.status.replaceAll("_", " ").toLowerCase()} sub={d.reasons.map((r) => r[0]).join(", ")} />
        </Pressable>
      ))}
    </View>
  );

  const ledger = (
    <View>
      <H2>Simulated orders</H2>
      {od.data && od.data.orders.length === 0 ? <Body muted>No orders yet.</Body> : null}
      {od.data?.orders.map((o) => (
        <OrderRow key={o.order_id} o={o} name={name} onCancel={() => act("cancel", () => api.cancel(token!, o.order_id))} />
      ))}

      <H2>Journal</H2>
      {jr.data ? (
        <>
          <Row label="Started at" value={money(jr.data.summary.start_value_cad)} />
          <Row label="Market moves" value={money(jr.data.summary.market_cad)} />
          <Row label="Costs" value={money(`-${jr.data.summary.costs_cad}`)} />
          <Row label="Change" value={money(jr.data.summary.change_cad)} strong />
          <Body muted>{jr.data.summary.note}</Body>
          {jr.data.entries
            .slice(-12)
            .reverse()
            .map((e) => (
              <View key={e.seq} style={{ flexDirection: "row", paddingVertical: space(2), borderBottomWidth: 1, borderBottomColor: color.rule }}>
                <Text style={[s.rowSub, { width: 120 }]}>{fmtTime(e.at)}</Text>
                <Text style={[s.rowLabel, { flex: 1 }]}>{e.summary}</Text>
              </View>
            ))}
        </>
      ) : jr.error ? (
        <ErrorNote error={jr.error} onRetry={jr.reload} />
      ) : (
        <Loading what="the journal" />
      )}
    </View>
  );

  // Desktop: status and action left; the plum band (paused) or the rule right; then the record.
  // Phones and tablets: one column. The same element tree serves every width.
  return (
    <View>
      <Columns left={status} right={L.wide ? (p.paused ? <PausedBand fill /> : ruleSection) : null} align="center" />
      <Columns
        left={
          <View>
            {L.wide && !p.paused ? null : ruleSection}
            {decisions}
          </View>
        }
        right={ledger}
        divider
      />
    </View>
  );
}

function OrderRow({ o, name, onCancel }: { o: Order; name: (id: string) => string; onCancel: () => void }) {
  const open = ["OPEN", "PARTIAL", "PENDING"].includes(o.status);
  const amount = o.quantity ? `${o.quantity} units` : `${o.currency} ${o.notional}`;
  return (
    <Card>
      <View style={{ flexDirection: "row", justifyContent: "space-between", alignItems: "center" }}>
        <Text style={s.h3}>
          {o.side === "BUY" ? "Buy" : "Sell"} {name(o.instrument_id)}
        </Text>
        <Pill text={o.status.replaceAll("_", " ").toLowerCase()} tone={o.status === "FILLED" ? "moss" : open ? "plum" : "ink"} />
      </View>
      <Row label="Requested" value={amount} />
      <Row label="Filled" value={`${o.filled_qty} for ${money(o.filled_value, o.currency)}`} />
      {o.fills?.map((f) => (
        <Row key={f.fill_id} label={`Simulated fill · session ${f.event_session}`} value={`${f.quantity} @ ${f.price}`} sub={`settles ${f.settle_date} · ${f.source}`} />
      ))}
      {open ? <Button label="Cancel remaining" kind="link" onPress={onCancel} /> : null}
    </Card>
  );
}
