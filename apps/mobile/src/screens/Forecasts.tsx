// Forecast distributions from the engine's stored E3 records: one horizon at a time, the 80% and
// 90% ranges as a bar, the after-cost expectation, and how earlier forecasts scored. Every figure
// comes from GET /v1/forecasts for the user's own demo session.
import React, { useState } from "react";
import { Pressable, Text, View } from "react-native";
import { api, ForecastRow, Forecasts } from "../api";
import { useLoad, useSession } from "../session";
import { color, font, space, TOUCH } from "../theme";
import { Body, Card, ErrorNote, fmtDate, Loading, Pill, s } from "../ui";

const HORIZONS = [1, 5, 20];

function sp(v: string | number, digits = 1): string {
  const n = typeof v === "number" ? v : Number(v);
  const x = (n * 100).toFixed(digits);
  return `${n > 0 ? "+" : n < 0 ? "−" : ""}${x.replace("-", "")}%`;
}

export function ForecastPanel({ names }: { names: Record<string, { name: string }> }) {
  const { token, version } = useSession();
  const [h, setH] = useState(20);
  const f = useLoad(() => api.forecasts(token!, h), [version, h]);
  return (
    <View>
      <View accessibilityRole="radiogroup" style={{ flexDirection: "row", gap: 8, marginBottom: space(2) }}>
        {HORIZONS.map((x) => (
          <Pressable
            key={x}
            onPress={() => setH(x)}
            accessibilityRole="radio"
            aria-checked={h === x}
            accessibilityLabel={`${x} session${x > 1 ? "s" : ""} ahead`}
            style={{
              minHeight: TOUCH,
              paddingHorizontal: space(3),
              borderRadius: 999,
              borderWidth: 1,
              justifyContent: "center",
              borderColor: h === x ? color.plum : color.rule,
              backgroundColor: h === x ? color.plum : "transparent",
            }}
          >
            <Text style={{ fontFamily: font.sans, color: h === x ? color.white : color.plum }}>
              {x} session{x > 1 ? "s" : ""}
            </Text>
          </Pressable>
        ))}
      </View>
      {f.loading && !f.data ? <Loading what="forecasts" /> : null}
      {f.error ? <ErrorNote error={f.error} onRetry={f.reload} /> : null}
      {f.data ? <Body_ f={f.data} names={names} /> : null}
    </View>
  );
}

function Body_({ f, names }: { f: Forecasts; names: Record<string, { name: string }> }) {
  const rows = [...f.forecasts].sort((a, b) => Number(b.held) - Number(a.held) || a.instrument_id.localeCompare(b.instrument_id));
  const cal = f.calibration[0];
  const missing = f.coverage.filter((c) => c.status !== "FORECAST");
  if (!rows.length)
    return (
      <Card tone="biscuit">
        <Text style={s.h3}>No forecast yet</Text>
        <Body>
          The model needs 21 closing prices, so its first forecasts appear at session 21 of the synthetic market. Advance
          the clock or start playing it on the Today tab.
        </Body>
        <Text style={s.rowSub}>{f.model_note}</Text>
      </Card>
    );
  const lo = Math.min(...rows.map((r) => Number(r.quantiles["0.05"])), 0);
  const hi = Math.max(...rows.map((r) => Number(r.quantiles["0.95"])), 0);
  const horizon = rows[0].horizon_sessions;
  return (
    <View>
      <Pill text="Illustrative model · not validated" tone="ribbon" />
      <Text style={[s.rowSub, { marginTop: space(2) }]}>
        Range of the {horizon}-session simple return, in each fund's own currency, made {fmtDate(f.as_of)} and due{" "}
        {rows[0].maturity_date ? fmtDate(rows[0].maturity_date + "T21:00:00Z") : "after the fixture ends"}. Thick bar: 80%
        range. Thin bar: 90%. Tick: median.
      </Text>
      {rows.map((r) => (
        <RangeRow key={r.forecast_id} r={r} lo={lo} hi={hi} name={names[r.instrument_id]?.name ?? r.instrument_id} />
      ))}
      {missing.length ? (
        <Text style={s.rowSub}>
          No forecast for: {missing.map((m) => `${names[m.instrument_id]?.name ?? m.instrument_id} (${m.status.replaceAll("_", " ").toLowerCase()}${m.reason ? `: ${m.reason}` : ""})`).join("; ")}.
        </Text>
      ) : null}

      <Card tone="biscuit">
        <Text style={s.h3}>How earlier {horizon}-session forecasts scored</Text>
        {cal && cal.scored ? (
          <Body>
            {cal.in_80} of {cal.scored} outcomes ({sp(cal.in_80 / cal.scored, 0).replace("+", "")}) fell inside the 80% range
            and {cal.in_90} ({sp(cal.in_90 / cal.scored, 0).replace("+", "")}) inside the 90% range.
            {cal.no_outcome ? ` ${cal.no_outcome} had no outcome (missing price).` : ""}
          </Body>
        ) : (
          <Body>No {horizon}-session forecast has reached its date yet.</Body>
        )}
        <Text style={s.rowSub}>{cal?.note}</Text>
        {f.recent_outcomes.slice(0, 4).map((o) => (
          <Text key={o.forecast_id} style={s.rowSub}>
            {names[o.instrument_id]?.name ?? o.instrument_id}: range {sp(o.q10)} to {sp(o.q90)}, actual {sp(o.realized_return)} on{" "}
            {o.realized_date} · {o.in_80 ? "inside" : "outside"}
          </Text>
        ))}
      </Card>
      <Text style={s.rowSub}>
        {f.model_id} v{f.model_version}. {f.model_note}
      </Text>
    </View>
  );
}

function RangeRow({ r, lo, hi, name }: { r: ForecastRow; lo: number; hi: number; name: string }) {
  const span = hi - lo || 1;
  const x = (v: string) => `${((Number(v) - lo) / span) * 100}%` as const;
  const w = (a: string, b: string) => `${((Number(b) - Number(a)) / span) * 100}%` as const;
  const q = r.quantiles;
  const label =
    `${name}: 80% range ${sp(q["0.10"])} to ${sp(q["0.90"])}, median ${sp(q["0.50"])}, ` +
    `expected after costs ${sp(r.expected_net, 2)}${r.held ? ", held" : ""}`;
  return (
    <View accessible accessibilityLabel={label} style={{ paddingVertical: space(2), borderBottomWidth: 1, borderBottomColor: color.rule }}>
      <View style={{ flexDirection: "row", justifyContent: "space-between" }}>
        <Text style={{ fontFamily: font.serif, fontSize: 16, color: color.ink, flex: 1 }}>
          {name}
          {r.held ? <Text style={{ fontFamily: font.sans, fontSize: 12, color: color.moss }}>  HELD</Text> : null}
        </Text>
        <Text style={{ fontFamily: font.sans, fontSize: 14, color: color.ink }}>
          {sp(q["0.10"])} to {sp(q["0.90"])}
        </Text>
      </View>
      <View style={{ height: 14, marginVertical: 6, position: "relative" }}>
        <View style={{ position: "absolute", left: x("0"), top: 0, bottom: 0, width: 1, backgroundColor: color.muted }} />
        <View style={{ position: "absolute", left: x(q["0.05"]), width: w(q["0.05"], q["0.95"]), top: 6, height: 2, backgroundColor: color.plum, opacity: 0.5 }} />
        <View style={{ position: "absolute", left: x(q["0.10"]), width: w(q["0.10"], q["0.90"]), top: 3, height: 8, backgroundColor: color.plum, borderRadius: 2 }} />
        <View style={{ position: "absolute", left: x(q["0.50"]), top: 0, bottom: 0, width: 2, backgroundColor: color.ribbon }} />
      </View>
      <Text style={s.rowSub}>
        Median {sp(q["0.50"])} · after est. costs {sp(r.expected_net, 2)}
        {r.sd_floor_applied ? " · width set by the model's minimum (price barely moved)" : ""}
      </Text>
    </View>
  );
}
