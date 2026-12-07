// Today: what needs attention now, the Practice balance, and the demo market clock.
import React from "react";
import { Text, View } from "react-native";
import { api, Portfolio, ProposalSummary } from "../api";
import { useCommand, useLoad, useSession } from "../session";
import { AutoplayControl, EngineStatusLine, useEngineStatus } from "./Engine";
import { space } from "../theme";
import {
  Art,
  Body,
  Button,
  Columns,
  ErrorNote,
  Eyebrow,
  fmtDate,
  fmtTime,
  H2,
  LedgerStrip,
  Loading,
  money,
  PausedBand,
  pct,
  Pill,
  Row,
  s,
  Sources,
  Title,
  useLayout,
} from "../ui";

export function Today() {
  const { token, version, changed, go, setTab } = useSession();
  const pf = useLoad(() => api.portfolio(token!), [version]);
  const pr = useLoad(() => api.proposals(token!), [version]);
  const orders = useLoad(() => api.orders(token!), [version]);
  const cmd = useCommand();
  const engine = useEngineStatus();
  const [last, setLast] = React.useState<string | null>(null);
  const L = useLayout(); // before any early return: hooks run in the same order every render

  if (pf.loading && !pf.data) return <Loading what="your Practice account" />;
  if (pf.error) return <ErrorNote error={pf.error} onRetry={pf.reload} />;
  const p = pf.data!;
  const pending = pr.data?.proposals.find((x) => x.status === "AWAITING_APPROVAL");
  const active = p.plans.find((x) => !["COMPLETED", "FAILED"].includes(x.status));
  const us = p.valuation.positions.find((x) => x.instrument_id === "syn:us-broad");
  const rule = p.rules.find((r) => r.status === "ACTIVE");
  const atEnd = p.clock.session >= p.clock.last_session;

  async function advance() {
    const r = await cmd.run("advance", () => api.advance(token!, 1));
    if (r) {
      setLast(describe(r.evaluations));
      changed();
      engine.refresh();
    }
  }

  const rulesRunning = p.rules.filter((r) => r.status === "ACTIVE").length;
  const total = money(p.valuation.total_cad);
  const cta = pending ? (
    <Button label="Review the proposal" onPress={() => go({ name: "proposal", id: pending.decision_id })} />
  ) : !rule ? (
    <Button label="Ask why my mix drifted" onPress={() => setTab("Ask")} />
  ) : (
    <Button label="See what the agent did" kind="secondary" onPress={() => setTab("Agent")} />
  );
  const decision = (
    <View>
      <Eyebrow>Today · {fmtDate(p.clock.at)}</Eyebrow>
      <Headline p={p} pending={pending} activeStatus={active?.status} ruleActive={!!rule} paused={p.paused} />
      {p.paused ? (
        <View accessibilityRole="alert" style={{ marginBottom: space(2) }}>
          <Pill text="Paused" tone="ribbon" />
          <Body style={{ marginTop: space(2) }}>No new simulated orders will be placed until you resume on the Agent tab.</Body>
        </View>
      ) : null}
      {L.phone ? null : <View style={{ alignSelf: "flex-start", minWidth: 280 }}>{cta}</View>}
      {L.phone ? null : <Text style={s.note}>No real orders sent · simulated money</Text>}
    </View>
  );
  // The river belongs to the ordinary state; the plum band replaces it while Practice is paused.
  const art = p.paused ? <PausedBand fill /> : <Art name="today-river-linocut" maxWidth={L.wide ? 580 : 601} />;
  const cells = [
    { label: "Practice balance", value: total.replace(/ CAD$/, ""), unit: "CAD", sub: `Valued ${fmtTime(p.valuation.as_of)}` },
    {
      label: "US fund share",
      value: pct(us?.weight),
      sub: rule ? `Target ${pct(rule.target_weight, 0)}, acts above ${pct(rule.upper_band, 0)}` : "No rule yet",
    },
    {
      label: "Rules running",
      value: String(rulesRunning),
      sub: p.paused ? "Paused" : rule ? (rule.approval === "AUTOMATIC" ? "Automatic in Practice" : "Show me first") : "Draft one in Ask",
    },
    { label: "Simulated orders", value: String(orders.data?.orders.length ?? "…"), sub: "Never reach a broker" },
  ];
  // Phones keep the main action in reach: two figures above it, two below.
  const ledger = <LedgerStrip cells={L.phone ? cells.slice(0, 2) : cells} />;

  return (
    <View>
      {/* Desktop: decision and action left, river right, ledger strip below. Phones: summary, river,
          ledger, then the action, above the tab bar. */}
      <Columns left={decision} right={art} ratio={[1.05, 1]} align="center" />
      {ledger}
      {L.phone ? (
        <>
          {cta}
          <Text style={[s.note, { textAlign: "center" }]}>No real orders sent · simulated money</Text>
          <LedgerStrip cells={cells.slice(2)} />
        </>
      ) : null}

      <Columns
        left={
          <View>
            <H2>Practice market clock</H2>
            <Body muted>
              The sample runs on a synthetic market. Each step moves to the next session's 5:00 p.m. ET check: simulated
              fills, settlements, forecasts and your rules run in order.
            </Body>
            <EngineStatusLine status={engine.status} error={engine.error} />
            <Row label="Session" value={`${p.clock.session + 1} of ${p.clock.last_session + 1}`} sub={p.clock.date} />
            <Button
              label={atEnd ? "End of the synthetic market" : "Advance one session"}
              kind="secondary"
              onPress={advance}
              disabled={atEnd}
              busy={cmd.busy === "advance"}
            />
            {last ? <Body live>{last}</Body> : null}
            {cmd.error ? <ErrorNote error={cmd.error} /> : null}
          </View>
        }
        right={
          <View style={L.wide ? { marginTop: space(5) } : undefined}>
            <AutoplayControl status={engine.status} onChange={engine.refresh} atEnd={atEnd} />
          </View>
        }
        divider
      />
      <Sources sources={p.sources} limitations={p.limitations} />
    </View>
  );
}

function Headline({
  p,
  pending,
  activeStatus,
  ruleActive,
  paused,
}: {
  p: Portfolio;
  pending?: ProposalSummary;
  activeStatus?: string;
  ruleActive: boolean;
  paused: boolean;
}) {
  if (pending)
    return (
      <>
        <Title display>One thing to review.</Title>
        <Body>
          Your rule found the US fund at {pct(pending.observed_weight)} and proposes a Practice rebalance. Nothing
          happens until you approve it.
        </Body>
      </>
    );
  if (activeStatus)
    return (
      <>
        <Title display>A rebalance is in progress.</Title>
        <Body>Status: {activeStatus.replaceAll("_", " ").toLowerCase()}. Advance the clock to let it finish.</Body>
      </>
    );
  if (!ruleActive)
    return (
      <>
        <Title display>Your sample is ready.</Title>
        <Body>
          It holds {p.valuation.positions.length} funds worth {money(p.valuation.total_cad)}. Ask Foldmark why the mix
          looks the way it does, or draft a rule to keep it in balance.
        </Body>
      </>
    );
  // While paused the rule keeps its consent but is not checked, so "its last check needed no action" would be stale.
  return (
    <>
      <Title display>Nothing to review.</Title>
      <Body>
        {paused
          ? "Your rule is still on, but it is not being checked while Practice is paused."
          : "Your rule is active and its last check needed no action."}
      </Body>
    </>
  );
}

function describe(ev: import("../api").AdvanceResult["evaluations"]): string {
  if (!ev.length) return "Moved one session. No active rule ran.";
  return (
    "Moved one session. " +
    ev
      .map((e) =>
        "skipped" in e
          ? `${e.rule_id}: skipped (${e.skipped.replaceAll("_", " ").toLowerCase()})`
          : `${e.rule_id}: ${e.action.toLowerCase()} (${e.status.replaceAll("_", " ").toLowerCase()})`,
      )
      .join("; ")
  );
}

