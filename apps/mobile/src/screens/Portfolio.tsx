// Portfolio: holdings, cash by state, FX, what the agent checked, and access.
import React from "react";
import { Text, View } from "react-native";
import { api, Position } from "../api";
import { useLoad, useSession } from "../session";
import { color, space } from "../theme";
import { Big, Body, Card, ErrorNote, Eyebrow, fmtTime, H2, Loading, money, pct, Pill, Row, s, Sources, Title } from "../ui";

export function Portfolio() {
  const { token, version } = useSession();
  const pf = useLoad(() => api.portfolio(token!), [version]);
  const sc = useLoad(() => api.scan(token!), [version]);
  if (pf.loading && !pf.data) return <Loading what="your portfolio" />;
  if (pf.error) return <ErrorNote error={pf.error} onRetry={pf.reload} />;
  const p = pf.data!;
  const v = p.valuation;
  const name = (id: string) => p.instruments[id]?.name ?? id;

  return (
    <View>
      <Title>Where your money sits.</Title>
      <Eyebrow>Practice portfolio · simulated</Eyebrow>
      <Big label={`Total ${money(v.total_cad)}`}>{money(v.total_cad)}</Big>
      <Body muted>Valued {fmtTime(v.as_of)} from {v.data_evidence.toLowerCase()} fixture closes.</Body>
      <WeightBar positions={v.positions} name={name} />

      <H2>Holdings</H2>
      {v.positions.map((x) => (
        <Row
          key={x.instrument_id}
          label={name(x.instrument_id)}
          value={money(x.value_cad)}
          sub={`${x.quantity} × ${x.price} ${x.currency} · ${pct(x.weight)} · price ${x.price_date}${
            x.age_sessions && x.age_sessions > 1 ? ` · STALE (${x.age_sessions} sessions old)` : ""
          }`}
        />
      ))}

      <H2>Cash</H2>
      {Object.keys(v.cash).length === 0 ? <Body muted>No cash balances.</Body> : null}
      {Object.entries(v.cash).map(([ccy, b]) => (
        <View key={ccy}>
          <Row label={`${ccy} available to trade`} value={money(b.available, ccy)} />
          <Row label={`${ccy} reserved for open orders`} value={money(b.reserved, ccy)} />
          <Row label={`${ccy} unsettled (sale proceeds, T+1)`} value={money(b.unsettled, ccy)} />
        </View>
      ))}
      <Row
        label="USD/CAD"
        value={v.fx_usdcad ?? "unavailable"}
        sub={`CAD per USD · ${v.fx_age_sessions === null ? "no rate" : `${v.fx_age_sessions} sessions old`}`}
      />
      <Row label="Costs paid" value={Object.entries(p.fees).map(([c, a]) => money(a, c)).join(", ") || money("0")} />

      <H2>What the agent checked</H2>
      {sc.loading && !sc.data ? <Loading what="the scan" /> : null}
      {sc.error ? <ErrorNote error={sc.error} onRetry={sc.reload} /> : null}
      {sc.data ? (
        <>
          <View style={{ flexDirection: "row", gap: space(6), marginBottom: space(2) }}>
            <Stat n={sc.data.universe_counts.requested} label="requested" />
            <Stat n={sc.data.universe_counts.fresh} label="fresh data" />
            <Stat n={sc.data.universe_counts.shortlisted} label="candidates" />
          </View>
          {sc.data.instruments.map((r) => (
            <Row
              key={r.instrument_id}
              label={sc.data!.names[r.instrument_id]?.name ?? r.instrument_id}
              value={r.status.replaceAll("_", " ").toLowerCase()}
              sub={r.reasons?.map((x) => x[1]).join("; ")}
            />
          ))}
          <Card tone="biscuit">
            <Text style={s.h3}>Forecast range</Text>
            <Body>Unavailable. {sc.data.forecast_range_note.replace(/^unavailable: /, "")}.</Body>
            <Body muted>{sc.data.model_note}</Body>
          </Card>
        </>
      ) : null}

      <H2>Broker connection</H2>
      <Row label="View-only access" value="Not connected" sub="Unavailable in this build" />
      <Row label="Live trading" value="Off" sub="This build has no live order route" />
      <Pill text="No real orders sent" tone="moss" />
      <Sources sources={p.sources} limitations={p.limitations} />
    </View>
  );
}

function Stat({ n, label }: { n: number; label: string }) {
  return (
    <View accessible accessibilityLabel={`${n} ${label}`}>
      <Text style={[s.big, { fontSize: 32 }]}>{n}</Text>
      <Text style={s.rowSub}>{label}</Text>
    </View>
  );
}

function WeightBar({ positions, name }: { positions: Position[]; name: (id: string) => string }) {
  const tones = [color.plum, color.moss, color.ribbon, color.ink];
  return (
    <View accessible accessibilityLabel={positions.map((p) => `${name(p.instrument_id)} ${pct(p.weight)}`).join(", ")}>
      <View style={{ flexDirection: "row", height: 14, marginVertical: space(3), borderRadius: 2, overflow: "hidden" }}>
        {positions.map((p, i) => (
          <View key={p.instrument_id} style={{ flex: Number(p.weight), backgroundColor: tones[i % tones.length] }} />
        ))}
      </View>
      {positions.map((p, i) => (
        <Text key={p.instrument_id} style={s.rowSub}>
          <Text style={{ color: tones[i % tones.length] }}>■</Text> {name(p.instrument_id)} {pct(p.weight)}
        </Text>
      ))}
    </View>
  );
}
