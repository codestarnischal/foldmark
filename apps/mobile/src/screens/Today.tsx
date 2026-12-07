// Today: what needs attention now, the Practice balance, and the demo market clock.
import React from "react";
import { View } from "react-native";
import { api, Portfolio, ProposalSummary } from "../api";
import { useCommand, useLoad, useSession } from "../session";
import { AutoplayControl, EngineStatusLine, useEngineStatus } from "./Engine";
import { space } from "../theme";
import {
  Body,
  Button,
  Card,
  ErrorNote,
  Eyebrow,
  fmtDate,
  fmtTime,
  H2,
  Loading,
  money,
  pct,
  Pill,
  Row,
  Sources,
  Title,
} from "../ui";

export function Today() {
  const { token, version, changed, go, setTab } = useSession();
  const pf = useLoad(() => api.portfolio(token!), [version]);
  const pr = useLoad(() => api.proposals(token!), [version]);
  const orders = useLoad(() => api.orders(token!), [version]);
  const cmd = useCommand();
  const engine = useEngineStatus();
  const [last, setLast] = React.useState<string | null>(null);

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

  return (
    <View>
      <Eyebrow>Today · {fmtDate(p.clock.at)}</Eyebrow>
      <Headline p={p} pending={pending} activeStatus={active?.status} ruleActive={!!rule} />
      {p.paused ? (
        <Card tone="biscuit">
          <Pill text="Paused" tone="ribbon" />
          <Body style={{ marginTop: space(2) }}>No new simulated orders will be placed until you resume on the Agent tab.</Body>
        </Card>
      ) : null}
      {pending ? (
        <Button label="Review the proposal" onPress={() => go({ name: "proposal", id: pending.decision_id })} />
      ) : !rule ? (
        <Button label="Ask why my mix drifted" onPress={() => setTab("Ask")} />
      ) : (
        <Button label="See what the agent did" kind="secondary" onPress={() => setTab("Agent")} />
      )}
      <Card>
        <Row label="Practice balance" value={money(p.valuation.total_cad)} strong sub={`Valued ${fmtTime(p.valuation.as_of)}`} />
        <Row label="US fund share" value={pct(us?.weight)} sub={rule ? `Rule target ${pct(rule.target_weight, 0)}, acts above ${pct(rule.upper_band, 0)}` : "No rule yet"} />
        <Row label="Simulated orders" value={String(orders.data?.orders.length ?? "…")} sub="Practice orders never reach a broker" />
      </Card>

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
      <AutoplayControl status={engine.status} onChange={engine.refresh} atEnd={atEnd} />
      <Sources sources={p.sources} limitations={p.limitations} />
    </View>
  );
}

function Headline({
  p,
  pending,
  activeStatus,
  ruleActive,
}: {
  p: Portfolio;
  pending?: ProposalSummary;
  activeStatus?: string;
  ruleActive: boolean;
}) {
  if (pending)
    return (
      <>
        <Title>One thing to review.</Title>
        <Body>
          Your rule found the US fund at {pct(pending.observed_weight)} and proposes a Practice rebalance. Nothing
          happens until you approve it.
        </Body>
      </>
    );
  if (activeStatus)
    return (
      <>
        <Title>A rebalance is in progress.</Title>
        <Body>Status: {activeStatus.replaceAll("_", " ").toLowerCase()}. Advance the clock to let it finish.</Body>
      </>
    );
  if (!ruleActive)
    return (
      <>
        <Title>Your sample is ready.</Title>
        <Body>
          It holds {p.valuation.positions.length} funds worth {money(p.valuation.total_cad)}. Ask Foldmark why the mix
          looks the way it does, or draft a rule to keep it in balance.
        </Body>
      </>
    );
  return (
    <>
      <Title>Nothing to review.</Title>
      <Body>Your rule is active and its last check needed no action.</Body>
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

