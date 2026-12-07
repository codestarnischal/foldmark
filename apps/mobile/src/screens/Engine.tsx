// The background engine as the user sees it: a status line (heartbeat, integrity check, halted)
// and the autoplay control that lets the engine play the demo market clock on a timer.
import React, { useEffect, useRef, useState } from "react";
import { Pressable, Text, View } from "react-native";
import { api, SystemStatus } from "../api";
import { useCommand, useSession } from "../session";
import { color, font, space, TOUCH } from "../theme";
import { Body, Button, Card, ErrorNote, Pill, s } from "../ui";

const POLL_MS = 3000;
const INTERVALS = [5, 15, 60];

// Engine times are real (wall-clock) times, unlike the simulated market dates around them, so
// they are shown relative to now rather than as dates that could be mistaken for market time.
function secondsFrom(iso: string): number {
  return Math.round((new Date(iso).getTime() - Date.now()) / 1000);
}
function ago(iso: string | null): string {
  if (!iso) return "never";
  const s = -secondsFrom(iso);
  return s < 60 ? `${Math.max(s, 0)} s ago` : s < 3600 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago`;
}

/** Polls /v1/system/status while mounted; bumps the session version when the clock moves. */
export function useEngineStatus() {
  const { token, changed } = useSession();
  const [status, setStatus] = useState<SystemStatus | null>(null);
  const [error, setError] = useState<unknown>(null);
  const seen = useRef<number | null>(null);
  const [n, setN] = useState(0);
  useEffect(() => {
    let live = true;
    async function tick() {
      try {
        const st = await api.status(token!);
        if (!live) return;
        setStatus(st);
        setError(null);
        const sess = st.you?.session ?? null;
        if (seen.current !== null && sess !== null && sess !== seen.current) changed();
        seen.current = sess;
      } catch (e) {
        if (live) setError(e);
      }
    }
    tick();
    const id = setInterval(tick, POLL_MS);
    return () => {
      live = false;
      clearInterval(id);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [token, n]);
  return { status, error, refresh: () => setN((x) => x + 1) };
}

export function EngineStatusLine({ status, error }: { status: SystemStatus | null; error: unknown }) {
  if (error) return <ErrorNote error={error} />;
  if (!status) return <Text style={s.rowSub}>Checking the background engine…</Text>;
  if (status.halted)
    return (
      <View accessibilityRole="alert">
        <Pill text="Engine halted" tone="ribbon" />
        <Body>{status.halt_reason}. Nothing will run until an operator investigates.</Body>
      </View>
    );
  const w = status.worker;
  const fresh = w.running && w.tick_age_seconds !== null && w.tick_age_seconds < 10;
  const text = !w.enabled
    ? "Background engine is off in this server (FOLDMARK_WORKER=0)."
    : fresh
      ? `Background engine running · checked ${Math.round(w.tick_age_seconds!)} s ago`
      : `Background engine not responding (last check ${ago(w.last_tick_at)})`;
  const ledger =
    status.integrity.ok === true
      ? `Ledger verified ${ago(status.integrity.checked_at)}`
      : status.integrity.ok === false
        ? "Ledger check failed"
        : "Ledger not checked yet";
  return (
    <View accessible accessibilityLabel={`${text}. ${ledger}.`} style={{ flexDirection: "row", alignItems: "center", gap: 8, marginVertical: space(2) }}>
      <View style={{ width: 10, height: 10, borderRadius: 5, backgroundColor: fresh ? color.moss : color.ribbon }} />
      <Text style={[s.rowSub, { flex: 1 }]}>
        {text} · {ledger} · jobs done {status.jobs.counts.DONE ?? 0}
        {status.jobs.failed ? ` · ${status.jobs.failed} failed` : ""}
      </Text>
    </View>
  );
}

export function AutoplayControl({ status, onChange, atEnd }: { status: SystemStatus | null; onChange: () => void; atEnd: boolean }) {
  const { token } = useSession();
  const cmd = useCommand();
  const a = status?.you?.autoplay;
  const [interval, setInterval_] = useState(15);
  const on = !!a?.enabled;
  async function set(enabled: boolean) {
    if (await cmd.run("autoplay", () => api.autoplay(token!, enabled, a?.interval_seconds ?? interval))) onChange();
  }
  return (
    <Card>
      <Text style={s.h3}>Play the market automatically</Text>
      <Body muted>
        The background engine moves the synthetic market forward one session at a time, as if you pressed Advance.
        Your rules run at each session. Simulated money only.
      </Body>
      {on ? (
        <Body live>
          Playing: one session every {a!.interval_seconds} s
          {a!.next_step_at ? ` · next step in about ${Math.max(secondsFrom(a!.next_step_at), 0)} s` : ""}.
        </Body>
      ) : (
        <>
          <View accessibilityRole="radiogroup" style={{ flexDirection: "row", gap: 8, marginVertical: space(2) }}>
            {INTERVALS.map((sec) => (
              <Pressable
                key={sec}
                onPress={() => setInterval_(sec)}
                accessibilityRole="radio"
                aria-checked={interval === sec}
                accessibilityLabel={`One session every ${sec} seconds`}
                style={{
                  minHeight: TOUCH,
                  paddingHorizontal: space(3),
                  borderRadius: 999,
                  borderWidth: 1,
                  justifyContent: "center",
                  borderColor: interval === sec ? color.plum : color.rule,
                  backgroundColor: interval === sec ? color.plum : "transparent",
                }}
              >
                <Text style={{ fontFamily: font.sans, color: interval === sec ? color.white : color.plum }}>every {sec} s</Text>
              </Pressable>
            ))}
          </View>
          {a?.stopped_reason ? <Text style={s.rowSub}>Last stopped: {a.stopped_reason}</Text> : null}
        </>
      )}
      <Button
        label={on ? "Stop playing" : atEnd ? "End of the synthetic market" : "Start playing"}
        kind="secondary"
        disabled={!status || status.halted || (!on && atEnd)}
        busy={cmd.busy === "autoplay"}
        onPress={() => set(!on)}
        hint={on ? "Stops the timer; nothing else changes" : "Advances the demo clock on a timer"}
      />
      {cmd.error ? <ErrorNote error={cmd.error} /> : null}
    </Card>
  );
}
