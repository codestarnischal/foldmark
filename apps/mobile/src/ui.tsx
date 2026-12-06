// Shared Foldmark components. Every control has an accessibility role and label, a 44-point
// minimum target, and a text state label (never colour alone). Text scales with system settings.
import React from "react";
import {
  ActivityIndicator,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  TextInputProps,
  View,
  ViewStyle,
} from "react-native";
import { ApiError, Source } from "./api";
import { color, font, space, TOUCH } from "./theme";

export function RibbonMark({ size = 22 }: { size?: number }) {
  // Two stacked red ribbons, after design/brand/foldmark-mark.svg.
  const w = size * 0.72;
  const h = size * 0.2;
  const band: ViewStyle = {
    width: w,
    height: h,
    backgroundColor: color.ribbon,
    borderRadius: h / 2.5,
    transform: [{ rotate: "-24deg" }],
  };
  return (
    <View
      accessible
      accessibilityRole="image"
      accessibilityLabel="Foldmark ribbon"
      style={{ width: size * 0.8, height: size, justifyContent: "center", alignItems: "center" }}
    >
      <View style={[band, { marginBottom: size * 0.14 }]} />
      <View style={band} />
    </View>
  );
}

export function Header({ mode, onBack, backLabel }: { mode?: string; onBack?: () => void; backLabel?: string }) {
  return (
    <View>
      <View style={s.header}>
        <View style={{ flexDirection: "row", alignItems: "center" }}>
          <RibbonMark />
          <Text style={s.wordmark} accessibilityRole="header">
            Foldmark
          </Text>
        </View>
        {mode ? (
          <View style={s.modeWrap}>
            <Text style={s.mode} accessibilityLabel={`Mode: ${mode}. Simulated money only.`}>
              {mode}
            </Text>
          </View>
        ) : null}
      </View>
      {onBack ? (
        <Pressable
          onPress={onBack}
          accessibilityRole="button"
          accessibilityLabel={backLabel ?? "Back"}
          style={s.back}
        >
          <Text style={s.backText}>← {backLabel ?? "Back"}</Text>
        </Pressable>
      ) : null}
    </View>
  );
}

export function Screen({ children, footer }: { children: React.ReactNode; footer?: React.ReactNode }) {
  return (
    <View style={{ flex: 1, backgroundColor: color.paper }}>
      <ScrollView contentContainerStyle={s.screen} keyboardShouldPersistTaps="handled">
        {children}
      </ScrollView>
      {footer}
    </View>
  );
}

export function Eyebrow({ children }: { children: React.ReactNode }) {
  return <Text style={s.eyebrow}>{children}</Text>;
}

export function Title({ children }: { children: React.ReactNode }) {
  return (
    <Text style={s.title} accessibilityRole="header">
      {children}
    </Text>
  );
}

export function H2({ children }: { children: React.ReactNode }) {
  return (
    <Text style={s.h2} accessibilityRole="header">
      {children}
    </Text>
  );
}

export function Body({
  children,
  muted,
  style,
  live,
}: {
  children: React.ReactNode;
  muted?: boolean;
  style?: object;
  live?: boolean;
}) {
  return (
    <Text style={[s.body, muted && { color: color.muted }, style]} accessibilityLiveRegion={live ? "polite" : undefined}>
      {children}
    </Text>
  );
}

export function Big({ children, label }: { children: React.ReactNode; label?: string }) {
  return (
    <Text style={s.big} accessibilityLabel={label}>
      {children}
    </Text>
  );
}

export function Button({
  label,
  onPress,
  kind = "primary",
  disabled,
  busy,
  hint,
}: {
  label: string;
  onPress: () => void;
  kind?: "primary" | "secondary" | "link" | "dark";
  disabled?: boolean;
  busy?: boolean;
  hint?: string;
}) {
  const off = disabled || busy;
  const style =
    kind === "primary" ? s.btnPrimary : kind === "dark" ? s.btnDark : kind === "secondary" ? s.btnSecondary : s.btnLink;
  const text = kind === "primary" || kind === "dark" ? s.btnTextLight : kind === "secondary" ? s.btnTextPlum : s.linkText;
  return (
    <Pressable
      onPress={off ? undefined : onPress}
      accessibilityRole="button"
      accessibilityLabel={label}
      accessibilityHint={hint}
      disabled={!!off}
      aria-disabled={!!off}
      aria-busy={!!busy}
      style={({ pressed }) => [style, off && { opacity: 0.5 }, pressed && !off && { opacity: 0.85 }]}
    >
      {busy ? <ActivityIndicator color={kind === "primary" || kind === "dark" ? color.white : color.plum} /> : null}
      <Text style={text}>{busy ? `${label}…` : label}</Text>
    </Pressable>
  );
}

export function Field(props: TextInputProps & { label: string }) {
  const { label, ...rest } = props;
  return (
    <View style={{ marginBottom: space(4) }}>
      <Text style={s.label} nativeID={`lbl-${label}`}>
        {label}
      </Text>
      <TextInput
        accessibilityLabel={label}
        placeholderTextColor={color.muted}
        style={s.input}
        {...rest}
      />
    </View>
  );
}

export function Card({ children, tone = "paper", style }: { children: React.ReactNode; tone?: "paper" | "biscuit" | "moss"; style?: object }) {
  const bg = tone === "biscuit" ? color.biscuit : tone === "moss" ? "#E4E6DC" : color.paper;
  return <View style={[s.card, { backgroundColor: bg }, style]}>{children}</View>;
}

export function Row({ label, value, sub, strong }: { label: string; value: string; sub?: string; strong?: boolean }) {
  return (
    <View style={s.row} accessible accessibilityLabel={`${label}: ${value}${sub ? `. ${sub}` : ""}`}>
      <View style={{ flex: 1, paddingRight: space(2) }}>
        <Text style={[s.rowLabel, strong && { fontWeight: "600" }]}>{label}</Text>
        {sub ? <Text style={s.rowSub}>{sub}</Text> : null}
      </View>
      <Text style={[s.rowValue, strong && { fontWeight: "700" }]}>{value}</Text>
    </View>
  );
}

export function Divider() {
  return <View style={{ height: 1, backgroundColor: color.rule, marginVertical: space(3) }} />;
}

export function Pill({ text, tone = "moss" }: { text: string; tone?: "moss" | "plum" | "ribbon" | "ink" }) {
  const c = tone === "plum" ? color.plum : tone === "ribbon" ? color.ribbon : tone === "ink" ? color.ink : color.moss;
  return (
    <View style={[s.pill, { borderColor: c }]}>
      <Text style={[s.pillText, { color: c }]}>{text}</Text>
    </View>
  );
}

export function Loading({ what }: { what: string }) {
  return (
    <View style={s.state} accessibilityLiveRegion="polite">
      <ActivityIndicator color={color.plum} />
      <Text style={[s.body, { marginTop: space(2) }]}>Loading {what}…</Text>
    </View>
  );
}

export function ErrorNote({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const e = error instanceof ApiError ? error : null;
  const offline = e?.code === "OFFLINE";
  return (
    <View style={[s.state, s.errorBox]} accessibilityRole="alert">
      <Text style={[s.h3, { color: color.ribbon }]}>{offline ? "Offline" : "Something needs attention"}</Text>
      <Text style={s.body}>{e ? e.message : String(error)}</Text>
      {e?.recovery ? <Text style={[s.body, { color: color.muted }]}>{e.recovery}</Text> : null}
      {e && !offline ? <Text style={s.code}>Code: {e.code}</Text> : null}
      {onRetry ? <Button label="Try again" kind="secondary" onPress={onRetry} /> : null}
    </View>
  );
}

export function Empty({ title, body }: { title: string; body: string }) {
  return (
    <View style={s.state}>
      <Text style={s.h3}>{title}</Text>
      <Text style={[s.body, { color: color.muted }]}>{body}</Text>
    </View>
  );
}

export function Sources({ sources, limitations }: { sources: Source[]; limitations?: string[] }) {
  return (
    <View style={{ marginTop: space(4) }} accessibilityLabel="Sources and limitations">
      {sources.map((x) => (
        <Text key={x.source + x.as_of} style={s.source}>
          Source: {x.source} · {x.evidence} · as of {fmtTime(x.as_of)}
        </Text>
      ))}
      {limitations?.map((l) => (
        <Text key={l} style={s.source}>
          · {l}
        </Text>
      ))}
    </View>
  );
}

export type Tab = "Today" | "Ask" | "Portfolio" | "Agent";

export function TabBar({ tab, onTab }: { tab: Tab; onTab: (t: Tab) => void }) {
  const tabs: Tab[] = ["Today", "Ask", "Portfolio", "Agent"];
  return (
    <View style={s.tabbar} accessibilityRole="tablist">
      {tabs.map((t) => {
        const on = t === tab;
        return (
          <Pressable
            key={t}
            onPress={() => onTab(t)}
            accessibilityRole="tab"
            accessibilityLabel={t}
            aria-selected={on}
            style={s.tab}
          >
            <Text style={[s.tabText, on && { color: color.plum, fontWeight: "700" }]}>{t}</Text>
            <View style={[s.tabLine, on && { backgroundColor: color.plum }]} />
          </Pressable>
        );
      })}
    </View>
  );
}

// -- formatting (display only; values come from the service as decimal strings) --------------
export function money(v: string | null | undefined, ccy = "CAD"): string {
  if (v === null || v === undefined) return "unavailable";
  const n = Number(v);
  const sign = n < 0 ? "−" : "";
  const abs = Math.abs(n).toLocaleString("en-CA", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return `${sign}$${abs} ${ccy}`;
}

export function pct(v: string | null | undefined, digits = 1): string {
  if (v === null || v === undefined) return "unavailable";
  return `${(Number(v) * 100).toFixed(digits)}%`;
}

export function fmtParam(field: string, v: string | null): string {
  if (v === null) return "none";
  if (field.includes("weight") || field.includes("band")) return pct(v, 0);
  if (field.includes("value")) return money(v);
  return v;
}

export function fmtTime(iso: string): string {
  const d = new Date(iso);
  return (
    d.toLocaleString("en-CA", {
      timeZone: "America/Toronto",
      year: "numeric",
      month: "short",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
    }) + " ET"
  );
}

export function fmtDate(iso: string): string {
  return new Date(iso).toLocaleDateString("en-CA", {
    timeZone: "America/Toronto",
    weekday: "short",
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

export const s = StyleSheet.create({
  screen: { padding: space(5), paddingBottom: space(10), maxWidth: 560, width: "100%", alignSelf: "center" },
  header: {
    flexDirection: "row",
    justifyContent: "space-between",
    alignItems: "center",
    paddingBottom: space(3),
    borderBottomWidth: 1,
    borderBottomColor: color.rule,
    marginBottom: space(4),
    minHeight: TOUCH,
  },
  wordmark: { fontFamily: font.serif, fontSize: 24, color: color.ink, marginLeft: space(2) },
  modeWrap: { borderLeftWidth: 1, borderLeftColor: color.rule, paddingLeft: space(3) },
  mode: { fontFamily: font.serif, color: color.plum, fontSize: 15 },
  back: { minHeight: TOUCH, justifyContent: "center", alignSelf: "flex-start" },
  backText: { fontFamily: font.sans, color: color.ink, fontSize: 15 },
  eyebrow: { fontFamily: font.sans, fontSize: 12, letterSpacing: 1.2, color: color.muted, textTransform: "uppercase", marginBottom: space(1) },
  title: { fontFamily: font.serif, fontSize: 36, lineHeight: 42, color: color.ink, marginBottom: space(3) },
  h2: { fontFamily: font.serif, fontSize: 24, lineHeight: 30, color: color.ink, marginTop: space(5), marginBottom: space(2) },
  h3: { fontFamily: font.serif, fontSize: 19, color: color.ink, marginBottom: space(1) },
  body: { fontFamily: font.sans, fontSize: 16, lineHeight: 23, color: color.ink, marginBottom: space(2) },
  big: { fontFamily: font.serif, fontSize: 40, color: color.ink, fontVariant: ["tabular-nums"] },
  label: { fontFamily: font.sans, fontSize: 14, color: color.ink, marginBottom: space(1) },
  input: {
    minHeight: TOUCH,
    borderWidth: 1,
    borderColor: color.rule,
    borderRadius: 4,
    paddingHorizontal: space(3),
    fontFamily: font.sans,
    fontSize: 17,
    color: color.ink,
    backgroundColor: "#FBF8F2",
  },
  btnPrimary: { minHeight: TOUCH + 4, backgroundColor: color.plum, borderRadius: 4, alignItems: "center", justifyContent: "center", flexDirection: "row", gap: 8, marginVertical: space(2), paddingHorizontal: space(4) },
  btnDark: { minHeight: TOUCH + 4, backgroundColor: color.ink, borderRadius: 4, alignItems: "center", justifyContent: "center", flexDirection: "row", gap: 8, marginVertical: space(2), paddingHorizontal: space(4) },
  btnSecondary: { minHeight: TOUCH, borderWidth: 1, borderColor: color.plum, borderRadius: 4, alignItems: "center", justifyContent: "center", flexDirection: "row", gap: 8, marginVertical: space(2), paddingHorizontal: space(4) },
  btnLink: { minHeight: TOUCH, alignItems: "center", justifyContent: "center", alignSelf: "center", paddingHorizontal: space(2) },
  btnTextLight: { color: color.white, fontFamily: font.sans, fontSize: 17, fontWeight: "600" },
  btnTextPlum: { color: color.plum, fontFamily: font.sans, fontSize: 16, fontWeight: "600" },
  linkText: { color: color.plum, fontFamily: font.sans, fontSize: 15, textDecorationLine: "underline" },
  card: { borderWidth: 1, borderColor: color.rule, borderRadius: 4, padding: space(4), marginVertical: space(2) },
  row: { flexDirection: "row", alignItems: "center", minHeight: TOUCH, borderBottomWidth: 1, borderBottomColor: color.rule, paddingVertical: space(1) },
  rowLabel: { fontFamily: font.sans, fontSize: 15, color: color.ink },
  rowSub: { fontFamily: font.sans, fontSize: 13, color: color.muted, marginTop: 2 },
  rowValue: { fontFamily: font.sans, fontSize: 16, color: color.ink, textAlign: "right", fontVariant: ["tabular-nums"] },
  pill: { borderWidth: 1, borderRadius: 999, paddingHorizontal: space(2), paddingVertical: 2, alignSelf: "flex-start" },
  pillText: { fontFamily: font.sans, fontSize: 13, fontWeight: "600" },
  state: { paddingVertical: space(6), alignItems: "flex-start" },
  errorBox: { borderLeftWidth: 3, borderLeftColor: color.ribbon, paddingLeft: space(3), paddingVertical: space(3) },
  code: { fontFamily: font.sans, fontSize: 13, color: color.muted, marginBottom: space(2) },
  source: { fontFamily: font.sans, fontSize: 12, lineHeight: 17, color: color.muted },
  tabbar: { flexDirection: "row", borderTopWidth: 1, borderTopColor: color.rule, backgroundColor: color.paper },
  tab: { flex: 1, minHeight: 56, alignItems: "center", justifyContent: "center" },
  tabText: { fontFamily: font.sans, fontSize: 14, color: color.ink },
  tabLine: { height: 2, width: 36, marginTop: 4, backgroundColor: "transparent" },
});
