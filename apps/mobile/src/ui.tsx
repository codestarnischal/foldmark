// Shared Foldmark components. Every control has an accessibility role and label, a 44-point
// minimum target, and a text state label (never colour alone). Text scales with system settings.
import React from "react";
import {
  ActivityIndicator,
  Image,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  TextInput,
  TextInputProps,
  useWindowDimensions,
  View,
  ViewStyle,
} from "react-native";
import { ApiError, Source } from "./api";
import { useSession } from "./session";
import { color, font, space, TOUCH } from "./theme";

// -- layout (design/README + the visual handoff: phone 360-599, tablet 600-1023, desktop >=1024) --
export type LayoutKind = "phone" | "tablet" | "wide";

export function useLayout() {
  const { width } = useWindowDimensions();
  const kind: LayoutKind = width >= 1024 ? "wide" : width >= 600 ? "tablet" : "phone";
  // Content area: 1,160 px centred on desktop; 20 px phone margins.
  const gutter = kind === "phone" ? 20 : kind === "tablet" ? 32 : 40;
  const content = kind === "wide" ? 1160 : kind === "tablet" ? 720 : 560;
  return { width, kind, wide: kind === "wide", phone: kind === "phone", gutter, content };
}

// -- brand and artwork (assets/brand, assets/art: copied unchanged from the handoff bundle) ------
// The wordmark PNG is the handoff's consistent fallback: the SVG's serif (Instrument Serif,
// Baskervville, P052) is not in the app's font stack, so the PNG renders the same everywhere.
const WORDMARK = { src: require("../assets/brand/foldmark-wordmark.png"), w: 950, h: 250 };
const MARK = { src: require("../assets/brand/foldmark-mark.svg"), w: 76, h: 80 };

// Each artwork frames one approved illustration (design/ASSET_PLACEMENT.csv). Sizes are the
// files' own viewBox sizes, so the aspect ratio is exact.
const ART = {
  "auth-paper-fold": { src: require("../assets/art/auth-paper-fold.svg"), w: 545, h: 303 },
  "verification-fold-line": { src: require("../assets/art/verification-fold-line.svg"), w: 486, h: 68 },
  "sample-leaf-boat": { src: require("../assets/art/sample-leaf-boat.svg"), w: 536, h: 334 },
  "today-river-linocut": { src: require("../assets/art/today-river-linocut.svg"), w: 601, h: 395 },
  "portfolio-access-fold": { src: require("../assets/art/portfolio-access-fold.svg"), w: 304, h: 171 },
  "cash-paper-fold": { src: require("../assets/art/cash-paper-fold.svg"), w: 289, h: 211 },
  "agent-pause-fold": { src: require("../assets/art/agent-pause-fold.svg"), w: 644, h: 268 },
  "trade-cost-globe": { src: require("../assets/art/trade-cost-globe.svg"), w: 586, h: 284 },
} as const;
export type ArtName = keyof typeof ART;
// Edge colour of agent-pause-fold.svg, so its band extends past the artwork without a seam.
export const BAND = "#3A1C32";
// The artwork files are SVG frames around raster art. React Native's Image has no SVG decoder on
// iOS/Android, so native builds omit the (decorative) artwork; every fact stays in text.
const ART_SUPPORTED = Platform.OS === "web";

export function Wordmark({ height = 30 }: { height?: number }) {
  return (
    <Image
      source={WORDMARK.src}
      testID="brand-wordmark"
      accessibilityRole="image"
      accessibilityLabel="Foldmark"
      resizeMode="contain"
      style={{ height, width: Math.round((height * WORDMARK.w) / WORDMARK.h) }}
    />
  );
}

export function Art({
  name,
  maxWidth,
  align = "center",
  bleed,
  style,
}: {
  name: ArtName;
  maxWidth?: number;
  align?: "center" | "flex-start" | "flex-end";
  // For artwork cut off at its right edge (a ribbon running off the page): below desktop width it
  // runs to the screen edge; on desktop it extends this many pixels to meet the column rule.
  bleed?: number;
  style?: ViewStyle;
}) {
  const L = useLayout();
  if (!ART_SUPPORTED) return null;
  const a = ART[name];
  const max = maxWidth ?? a.w;
  const run: ViewStyle | null =
    bleed === undefined
      ? null
      : L.wide
        ? { alignSelf: "flex-end", marginRight: -bleed }
        : { alignSelf: "flex-end", marginRight: -L.gutter, width: Math.min(max, L.width - L.gutter) };
  // Decorative: hidden from assistive technology (alt=""); the screen's text carries the meaning.
  // The box takes the artwork's exact aspect ratio and the image fills it, so no space is added
  // above or below at any width.
  return (
    <View
      testID={`art-${name}`}
      aria-hidden
      style={[
        { width: "100%", maxWidth: max, aspectRatio: a.w / a.h, alignSelf: align, marginVertical: space(4) },
        run,
        style,
      ]}
    >
      <Image source={a.src} resizeMode="contain" style={{ width: "100%", height: "100%" }} />
    </View>
  );
}

// Two columns on desktop; one column, in reading order, below 1,024 px. The element tree is the
// same at every width (only styles change), so a resize or rotation keeps component state.
export function Columns({
  left,
  right,
  ratio = [1, 1],
  gap = 56,
  align = "flex-start",
  divider,
}: {
  left: React.ReactNode;
  right: React.ReactNode;
  ratio?: [number, number];
  gap?: number;
  align?: "flex-start" | "center";
  divider?: boolean; // a thin rule between the columns (desktop)
}) {
  const { wide } = useLayout();
  return (
    <View style={wide ? { flexDirection: "row", gap, alignItems: align } : undefined}>
      <View style={wide ? { flex: ratio[0], minWidth: 0 } : undefined}>{left}</View>
      <View
        style={
          wide
            ? [
                { flex: ratio[1], minWidth: 0 },
                divider ? { borderLeftWidth: 1, borderLeftColor: color.rule, paddingLeft: gap } : null,
              ]
            : undefined
        }
      >
        {right}
      </View>
    </View>
  );
}

// Ledger strip: label, serif figure, note; thin rules between cells (Today, desktop and phone).
// Desktop: one row. Tablet: the first cell on its own row, the rest below. Phones: one row of the
// cells given (Today passes two above its main action and the rest below it).
export type LedgerCell = { label: string; value: string; unit?: string; sub?: string };

export function LedgerStrip({ cells }: { cells: LedgerCell[] }) {
  const L = useLayout();
  const lead = L.kind === "tablet" && cells.length > 3;
  const rows: LedgerCell[][] = lead ? [cells.slice(0, 1), cells.slice(1)] : [cells];
  const size = L.wide ? null : L.phone ? { fontSize: 26, lineHeight: 32 } : null;
  return (
    <View style={{ borderTopWidth: 1, borderTopColor: color.rule, marginVertical: space(4) }} testID="ledger-strip">
      {rows.map((row, r) => (
        <View
          key={r}
          style={{ flexDirection: "row", borderBottomWidth: r < rows.length - 1 ? 1 : 0, borderBottomColor: color.rule }}
        >
          {row.map((c, i) => (
            <View
              key={c.label}
              accessible
              accessibilityLabel={`${c.label}: ${c.value}${c.unit ? ` ${c.unit}` : ""}${c.sub ? `. ${c.sub}` : ""}`}
              style={{
                flex: 1,
                paddingVertical: space(3),
                paddingLeft: i === 0 ? 0 : space(L.phone ? 3 : 6),
                paddingRight: space(2),
                borderLeftWidth: i === 0 ? 0 : 1,
                borderLeftColor: color.rule,
              }}
            >
              <Text style={s.ledgerLabel}>{c.label}</Text>
              <Text style={[s.ledgerValue, size, lead && (r === 0 ? { fontSize: 32, lineHeight: 38 } : { fontSize: 26, lineHeight: 32 })]}>
                {c.value}
                {c.unit ? <Text style={s.ledgerUnit}> {c.unit}</Text> : null}
              </Text>
              {c.sub ? <Text style={s.rowSub}>{c.sub}</Text> : null}
            </View>
          ))}
        </View>
      ))}
    </View>
  );
}

// The plum band of the handoff (agent-pause-fold): shown only while Practice is paused.
export function PausedBand({ fill }: { fill?: boolean }) {
  const L = useLayout();
  if (!ART_SUPPORTED) return null;
  return (
    <View
      testID="paused-band"
      aria-hidden
      style={{
        backgroundColor: BAND,
        justifyContent: "center",
        alignItems: "center",
        marginVertical: space(4),
        // Full-bleed on phones and tablets: cancel the screen margins.
        marginHorizontal: L.wide ? 0 : -L.gutter,
        minHeight: fill && L.wide ? 420 : undefined,
        borderRadius: L.wide ? 2 : 0,
      }}
    >
      <Art name="agent-pause-fold" maxWidth={644} style={{ marginVertical: 0 }} />
    </View>
  );
}

export function RibbonMark({ size = 22 }: { size?: number }) {
  // The ribbon mark alone, for compact placements (assets/brand/foldmark-mark.svg).
  if (ART_SUPPORTED)
    return (
      <Image
        source={MARK.src}
        accessibilityRole="image"
        accessibilityLabel="Foldmark ribbon"
        style={{ width: (size * MARK.w) / MARK.h, height: size }}
      />
    );
  // Native fallback: the same two ribbons drawn with views.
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

export function Header({
  mode,
  onBack,
  backLabel,
  nav,
}: {
  mode?: string;
  onBack?: () => void;
  backLabel?: string;
  nav?: boolean; // desktop: Today, Ask, Portfolio and Agent sit in the header instead of a tab bar
}) {
  const L = useLayout();
  const ses = useSession();
  return (
    <View>
      <View style={[s.header, L.wide && { minHeight: 72, marginBottom: space(6) }]}>
        <Wordmark height={L.phone ? 28 : 34} />
        {nav && L.wide ? <NavTabs tab={ses.tab} onTab={ses.setTab} /> : <View style={{ flex: 1 }} />}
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

function NavTabs({ tab, onTab }: { tab: Tab; onTab: (t: Tab) => void }) {
  return (
    <View style={{ flex: 1, flexDirection: "row", marginLeft: space(14), gap: space(8) }} accessibilityRole="tablist">
      {TABS.map((t) => {
        const on = t === tab;
        return (
          <Pressable
            key={t}
            onPress={() => onTab(t)}
            accessibilityRole="tab"
            accessibilityLabel={t}
            aria-selected={on}
            style={{ minHeight: TOUCH, justifyContent: "center" }}
          >
            <Text style={[s.navText, on && { color: color.plum, fontWeight: "700" }]}>{t}</Text>
            <View style={[s.navLine, on && { backgroundColor: color.plum }]} />
          </Pressable>
        );
      })}
    </View>
  );
}

export function Screen({ children, footer }: { children: React.ReactNode; footer?: React.ReactNode }) {
  const L = useLayout();
  return (
    <View style={{ flex: 1, backgroundColor: color.paper }}>
      <ScrollView
        contentContainerStyle={[s.screen, { paddingHorizontal: L.gutter, maxWidth: L.content + 2 * L.gutter }]}
        keyboardShouldPersistTaps="handled"
      >
        {children}
      </ScrollView>
      {footer}
    </View>
  );
}

export function Eyebrow({ children }: { children: React.ReactNode }) {
  return <Text style={s.eyebrow}>{children}</Text>;
}

export function Title({ children, display }: { children: React.ReactNode; display?: boolean }) {
  // display: the large editorial headline of sign-in, Today and status screens.
  const L = useLayout();
  const big = display ? (L.wide ? { fontSize: 64, lineHeight: 70 } : L.phone ? { fontSize: 44, lineHeight: 50 } : { fontSize: 52, lineHeight: 58 }) : null;
  return (
    <Text style={[s.title, big, display && { letterSpacing: -0.5 }]} accessibilityRole="header">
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
const TABS: Tab[] = ["Today", "Ask", "Portfolio", "Agent"];

export function TabBar({ tab, onTab }: { tab: Tab; onTab: (t: Tab) => void }) {
  return (
    <View style={s.tabbar} accessibilityRole="tablist">
      {TABS.map((t) => {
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
  screen: { paddingTop: space(5), paddingBottom: space(10), width: "100%", alignSelf: "center" },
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
  modeWrap: { borderLeftWidth: 1, borderLeftColor: color.rule, paddingLeft: space(3), marginLeft: space(3) },
  navText: { fontFamily: font.sans, fontSize: 16, color: color.ink },
  navLine: { height: 2, marginTop: 6, backgroundColor: "transparent" },
  ledgerLabel: { fontFamily: font.sans, fontSize: 14, color: color.ink, marginBottom: 2 },
  ledgerValue: { fontFamily: font.serif, fontSize: 36, lineHeight: 42, color: color.ink, fontVariant: ["tabular-nums"] },
  ledgerUnit: { fontFamily: font.sans, fontSize: 15, color: color.muted },
  note: { fontFamily: font.sans, fontSize: 15, fontStyle: "italic", color: color.muted, marginBottom: space(2) },
  mode: { fontFamily: font.serif, color: color.plum, fontSize: 17, fontWeight: "600" },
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
