// Ask Foldmark: typed answers from the service. Chat reads engine records, drafts rules and
// Practice runs, and appends receipts; it changes nothing itself. Every number in an answer lists
// the record it came from. A control in an answer runs only when pressed, and the server checks
// the command again (rule consent, Practice run, approval bound to an order sheet, pause, resume).
import React, { useState } from "react";
import { Pressable, Text, TextInput, View } from "react-native";
import {
  api,
  ApproveResult,
  AskAction,
  AskOutcome,
  AskReply,
  Claim,
  DraftFacts,
  Order,
  PracticeRunResult,
  ReceiptRecord,
} from "../api";
import { useCommand, useLoad, useSession } from "../session";
import { color, font, space, TOUCH } from "../theme";
import {
  Body,
  Button,
  Card,
  Columns,
  ErrorNote,
  Eyebrow,
  fmtParam,
  fmtTime,
  money,
  pct,
  RibbonMark,
  Row,
  s,
  Sources,
  Title,
  useLayout,
} from "../ui";

// The seven structured flows first, then two explainers.
const SUGGESTIONS = [
  "What changed today?",
  "What would you do with the cash?",
  "Keep my portfolio close to 60% US and 40% Canada",
  "Run it in Practice and show me next week",
  "Why didn't you trade?",
  "Approve this trade",
  "Pause the agent",
  "Why did my mix drift?",
  "Could $2,000 become $100,000 in a year?",
];

const FLOW_LABEL: Record<string, string> = {
  WHAT_CHANGED: "What changed",
  CASH_IDEAS: "Cash",
  KEEP_MIX: "Keep my mix",
  PRACTICE_RUN: "Practice run",
  WHY_NO_TRADE: "Why no trade",
  APPROVE_TRADE: "Approval",
  PAUSE: "Pause",
};

type Names = (id: string | null | undefined) => string;

export function Ask() {
  const { token, chat, setChat, version } = useSession();
  const [text, setText] = useState("");
  const cmd = useCommand();
  const L = useLayout();
  const pf = useLoad(() => api.portfolio(token!), [version]);
  const tools = useLoad(() => api.askTools(token!), []);
  const name: Names = (id) => (id ? (pf.data?.instruments[id]?.name ?? id) : "cash");

  async function send(message: string) {
    const m = message.trim();
    if (!m) return;
    setText("");
    setChat((c) => [...c, { who: "me", text: m }]);
    const r = await cmd.run("ask", () => api.ask(token!, m));
    if (r) setChat((c) => [...c, { who: "foldmark", text: r.answer, reply: r }]);
  }

  const chips = (
    <View style={{ flexDirection: L.wide ? "column" : "row", flexWrap: "wrap", gap: 8, marginVertical: space(3) }}>
      {SUGGESTIONS.map((q) => (
        <Pressable
          key={q}
          onPress={() => send(q)}
          accessibilityRole="button"
          accessibilityLabel={`Ask: ${q}`}
          style={[bubble.chip, L.wide && { alignSelf: "stretch" }]}
        >
          <Text style={bubble.chipText}>{q}</Text>
        </Pressable>
      ))}
    </View>
  );

  const conversation = (
    <View>
      <Title display={L.wide}>Ask Foldmark</Title>
      {chat.length === 0 ? (
        <Body muted>
          Answers come from the Practice engine's own records. Each number lists its source, and nothing changes until
          you press a control.
        </Body>
      ) : null}
      {chat.map((t, i) =>
        t.who === "me" ? (
          <View key={i} style={bubble.me} accessible accessibilityLabel={`You asked: ${t.text}`}>
            <Text style={bubble.meText}>{t.text}</Text>
          </View>
        ) : (
          <Reply
            key={i}
            r={t.reply!}
            name={name}
            outcomes={t.outcomes ?? {}}
            onOutcome={(key, o) =>
              setChat((c) => c.map((x, j) => (j === i ? { ...x, outcomes: { ...(x.outcomes ?? {}), [key]: o } } : x)))
            }
          />
        ),
      )}
      {cmd.busy ? <Body muted live>Foldmark is checking…</Body> : null}
      {cmd.error ? <ErrorNote error={cmd.error} /> : null}
      {L.wide ? null : chips}
      <View style={[bubble.inputRow, L.wide && { marginTop: space(4) }]}>
        <TextInput
          value={text}
          onChangeText={setText}
          placeholder="Ask about your portfolio…"
          placeholderTextColor={color.muted}
          accessibilityLabel="Ask about your portfolio"
          style={[s.input, { flex: 1 }]}
          onSubmitEditing={() => send(text)}
          maxLength={500}
        />
        <Pressable onPress={() => send(text)} accessibilityRole="button" accessibilityLabel="Send question" style={bubble.send}>
          <Text style={{ color: color.white, fontSize: 18 }}>→</Text>
        </Pressable>
      </View>
    </View>
  );

  const lm = tools.data?.language_model;
  const about = (
    <View style={L.wide ? undefined : { marginTop: space(6) }}>
      {L.wide ? <Eyebrow>Try asking</Eyebrow> : null}
      {L.wide ? chips : null}
      <Text style={[s.h3, { marginTop: space(4) }]}>How answers work</Text>
      <Body muted>
        Foldmark reads typed records: your Practice ledger, the synthetic market, the illustrative model and the
        rule policy{tools.data ? ` (${tools.data.tools.length} allowlisted tools, none of which can trade)` : ""}.
      </Body>
      <Body muted>
        Chat can draft a rule or a Practice run and save a receipt. Confirming, running, approving, pausing and resuming
        are buttons you press; the server checks each one again.
      </Body>
      <Body muted>
        Language model: {lm ? (lm.enabled ? `on (${lm.provider}, ${lm.model}); it only routes and rewords` : "off; answers are deterministic") : "…"}.
        Live trading is off and cannot be turned on from chat.
      </Body>
    </View>
  );

  return <Columns left={conversation} right={about} ratio={[1.75, 1]} divider />;
}

type Recorder = (key: string, o: AskOutcome) => void;

function Reply({
  r,
  name,
  outcomes,
  onOutcome,
}: {
  r: AskReply;
  name: Names;
  outcomes: Record<string, AskOutcome>;
  onOutcome: Recorder;
}) {
  const { go } = useSession();
  const [open, setOpen] = useState(false);
  const draft = r.flow === "KEEP_MIX" && "draft_id" in r.facts ? (r.facts as unknown as DraftFacts) : null;
  const supported = r.intent === "UNSUPPORTED" ? (r.facts.supported as string[]) : null;
  const controls = r.actions.filter((a) => !(draft && a.kind === "CONFIRM_RULE"));
  return (
    <View style={bubble.reply} testID="ask-reply">
      <View style={{ flexDirection: "row", alignItems: "center", gap: 8, marginBottom: space(1) }}>
        <RibbonMark size={16} />
        <Text style={s.rowSub}>Foldmark{r.flow ? ` · ${FLOW_LABEL[r.flow] ?? r.flow}` : ""}</Text>
      </View>
      <Text style={s.body} accessibilityLabel={`Foldmark: ${r.answer}`}>
        {r.answer}
      </Text>
      {r.answer_deterministic ? (
        <Text style={s.source}>Reworded by a language model from the numbers below. Original: {r.answer_deterministic}</Text>
      ) : null}

      {draft ? <DraftCard draft={draft} action={r.actions.find((a) => a.kind === "CONFIRM_RULE")} onReview={(d) => go({ name: "ruleApproval", draft: d })} /> : null}
      {r.flow === "CASH_IDEAS" ? <CashTable facts={r.facts} name={name} /> : null}
      {r.flow === "PRACTICE_RUN" && Array.isArray(r.facts.schedule) ? <Schedule facts={r.facts} /> : null}
      {r.flow === "APPROVE_TRADE" && r.facts.proposal ? <OrderSheet facts={r.facts} name={name} /> : null}
      {r.flow === "PAUSE" ? <PauseFacts facts={r.facts} /> : null}
      {supported ? supported.map((q) => <Body key={q} muted>· {q}</Body>) : null}

      {controls.map((a) => (
        <ActionControl
          key={a.kind + a.path}
          a={a}
          r={r}
          name={name}
          outcome={outcomes[a.kind + a.path]}
          onOutcome={(o) => onOutcome(a.kind + a.path, o)}
        />
      ))}

      {r.claims.length ? (
        <Pressable
          onPress={() => setOpen((o) => !o)}
          accessibilityRole="button"
          accessibilityLabel={`${open ? "Hide" : "Show"} sources for ${r.claims.length} numbers`}
          aria-expanded={open}
          style={{ minHeight: TOUCH, justifyContent: "center", alignSelf: "flex-start" }}
        >
          <Text style={s.linkText}>
            {open ? "Hide" : "Show"} sources for {r.claims.length} number{r.claims.length === 1 ? "" : "s"}
          </Text>
        </Pressable>
      ) : null}
      {open ? r.claims.map((c) => <ClaimRow key={c.id} c={c} />) : null}
      <Text style={s.source}>
        Intent: {r.engine.intent_by} · wording: {r.engine.phrased_by} · grounding {r.engine.grounding.toLowerCase()}.{" "}
        {r.changes_state ? "" : "This answer changed nothing in your account."}
        {r.records_written.length ? ` Saved: ${summarize(r.records_written)}.` : ""}
      </Text>
      <Sources sources={r.sources} />
    </View>
  );
}

function summarize(kinds: string[]): string {
  const n: Record<string, number> = {};
  for (const k of kinds) n[k] = (n[k] ?? 0) + 1;
  return Object.entries(n)
    .map(([k, c]) => (c > 1 ? `${c} ${k.replace("draft.", "")} records` : `${k.replace("draft.", "")} record`))
    .join(", ");
}

function ClaimRow({ c }: { c: Claim }) {
  return (
    <View
      accessible
      accessibilityLabel={`${c.label}: ${c.display}. Source ${c.source}, ${c.evidence.toLowerCase()}, ${c.ref_kind} ${c.ref_id}`}
      style={{ paddingVertical: space(2), borderBottomWidth: 1, borderBottomColor: color.rule }}
    >
      <Text style={s.rowLabel}>
        <Text style={{ fontWeight: "700" }}>{c.display}</Text> · {c.label}
      </Text>
      <Text style={s.source}>
        {c.source} · {c.evidence.toLowerCase()} · {c.ref_kind} {c.ref_id}
      </Text>
    </View>
  );
}

function DraftCard({ draft, action, onReview }: { draft: DraftFacts; action?: AskAction; onReview: (d: DraftFacts) => void }) {
  return (
    <Card tone="biscuit">
      <Text style={s.h3}>Draft rule v{draft.draft.version}</Text>
      {draft.diff.map((d) => (
        <Row
          key={d.field}
          label={d.field.replaceAll("_", " ")}
          value={fmtParam(d.field, d.to)}
          sub={d.from === null ? "new" : `was ${fmtParam(d.field, d.from)}`}
        />
      ))}
      <Body muted>
        Mode: {draft.draft.mode}. Review after {draft.draft.expires_after_days} days.
      </Body>
      {action ? (
        <Button label={action.label} onPress={() => onReview(draft)} hint="Shows the rule before anything changes" />
      ) : null}
      {action?.note ? <Body muted>{action.note}</Body> : null}
    </Card>
  );
}

function CashTable({ facts, name }: { facts: Record<string, unknown>; name: Names }) {
  const ranking = (facts.ranking as { rank: number; action: string; instrument_id: string | null; receipt_id: string }[]) ?? [];
  const options = (facts.options as { feasible: boolean; blocked_by: string[]; signal?: { expected_net: string }; expected_return?: string }[]) ?? [];
  const cash = facts.cash_cad_equivalent as { available: string; reserved: string; unsettled: string } | undefined;
  return (
    <View accessibilityLabel="Ranked options">
      {cash ? <Row label="Settled cash available" value={money(cash.available)} sub={`${money(cash.reserved)} reserved · ${money(cash.unsettled)} unsettled`} /> : null}
      {ranking.map((x, i) => {
        const o = options[i];
        const exp = o?.signal ? pct(o.signal.expected_net, 2) : pct(o?.expected_return ?? "0", 2);
        return (
          <Row
            key={x.receipt_id}
            label={`${x.rank}. ${x.action === "HOLD" ? "Hold cash" : `Buy ${name(x.instrument_id)}`}`}
            value={exp}
            sub={`${o?.signal ? "expected after costs (model)" : "expected"} · ${o?.feasible ? "feasible" : `blocked: ${o?.blocked_by.join(", ").toLowerCase()}`} · receipt ${x.receipt_id}`}
          />
        );
      })}
    </View>
  );
}

function Schedule({ facts }: { facts: Record<string, unknown> }) {
  const sched = facts.schedule as { session: number; date: string }[];
  return (
    <Row
      label={`Schedule: ${sched.length} session${sched.length === 1 ? "" : "s"}`}
      value={`${sched[0].date} → ${sched[sched.length - 1].date}`}
      sub={sched.map((x) => x.date).join(" · ")}
    />
  );
}

function OrderSheet({ facts, name }: { facts: Record<string, unknown>; name: Names }) {
  const p = facts.proposal as {
    order_sheet: Record<string, string | null>;
    sheet_digest: string;
    client_order_id: string;
    follow_on_leg: { side: string; instrument_id: string; amount: string };
    est_costs_cad: string;
    expires_at: string;
  };
  const o = p.order_sheet;
  return (
    <Card tone="biscuit">
      <Text style={s.h3}>Order sheet you would approve</Text>
      <Row label={`${o.side === "SELL" ? "Sell" : "Buy"} ${name(o.instrument_id)}`} value={`${o.quantity} units`} sub={`${o.order_type} · ${o.time_in_force} · mode ${o.mode}`} />
      <Row label={`Then ${p.follow_on_leg.side.toLowerCase()} ${name(p.follow_on_leg.instrument_id)}`} value="sized at execution" sub={p.follow_on_leg.amount} />
      <Row label="Estimated costs" value={money(p.est_costs_cad)} />
      <Row label="Expires" value={fmtTime(p.expires_at)} />
      <Row label="Client order id" value={p.client_order_id} />
      <Row label="Sheet digest" value={`${p.sheet_digest.slice(0, 16)}…`} sub="Your approval is bound to this exact sheet" />
    </Card>
  );
}

function PauseFacts({ facts }: { facts: Record<string, unknown> }) {
  const open = (facts.open_orders as unknown[]) ?? [];
  const scopes = (facts.scopes as { scope: string; id: string; effect: string }[]) ?? [];
  return (
    <View>
      <Row label="Practice account" value={facts.paused ? "Paused" : "Running"} />
      <Row label="Open simulated orders" value={String(open.length)} sub={facts.paused ? "Stopped at their next simulated step" : "Can still fill until you pause"} />
      {scopes.map((x) => (
        <Row
          key={x.scope + x.id}
          label={x.scope === "account" ? "Covers your whole Practice account" : x.scope === "rule" ? `Covers rule ${x.id}` : `Covers rebalance ${x.id}`}
          value=""
          sub={x.effect}
        />
      ))}
    </View>
  );
}

// Runs one offered control. Each kind maps to one typed API call; ids and digests are checked
// against their formats first, and the server validates the command again. The outcome is kept
// with the chat turn, so the result (not the button) shows from then on.
function ActionControl({
  a,
  r,
  name,
  outcome,
  onOutcome,
}: {
  a: AskAction;
  r: AskReply;
  name: Names;
  outcome?: AskOutcome;
  onOutcome: (o: AskOutcome) => void;
}) {
  const { token, go, changed } = useSession();
  const cmd = useCommand();
  const last = a.path.split("/").pop() ?? "";

  async function press() {
    switch (a.kind) {
      case "CONFIRM_RULE": {
        go({ name: "ruleApproval", draft: r.facts as unknown as DraftFacts });
        return;
      }
      case "START_PRACTICE_RUN": {
        const id = String(a.body.run_id ?? "");
        if (!/^run-[0-9a-f]{12}$/.test(id)) return;
        const res = await cmd.run("run", () => api.practiceRun(token!, id));
        if (res) {
          onOutcome({ kind: "run", res });
          changed();
        }
        return;
      }
      case "APPROVE_PRACTICE_PROPOSAL": {
        const digest = String(a.body.sheet_digest ?? "");
        const proposal = r.facts.proposal as { decision_id: string } | undefined;
        if (!proposal || !/^[0-9a-f]{64}$/.test(digest) || last !== "approve") return;
        const res = await cmd.run("approve", () => api.approve(token!, proposal.decision_id, digest));
        if (res) {
          onOutcome({ kind: "approve", res });
          changed();
        }
        return;
      }
      case "PAUSE": {
        const res = await cmd.run("pause", () => api.pause(token!));
        if (res) {
          onOutcome({ kind: "pause", receipt: res.pause_receipt });
          changed();
        }
        return;
      }
      case "RESUME": {
        const res = await cmd.run("resume", () => api.resume(token!));
        if (res) {
          onOutcome({ kind: "resume" });
          changed();
        }
        return;
      }
      case "OPEN_DECISION": {
        go({ name: "receipt", id: decodeURIComponent(last) });
        return;
      }
      case "OPEN_RECEIPT": {
        const res = await cmd.run("receipt", () => api.receipt(token!, decodeURIComponent(last)));
        if (res) onOutcome({ kind: "receipt", rec: res });
        return;
      }
    }
  }

  const result = outcome ? <Outcome o={outcome} name={name} /> : null;
  const command = ["START_PRACTICE_RUN", "APPROVE_PRACTICE_PROPOSAL", "PAUSE", "RESUME"].includes(a.kind);
  return (
    <View>
      {!(command && outcome) ? (
        <Button
          label={a.label}
          kind={a.primary ? (a.kind === "PAUSE" ? "dark" : "primary") : "link"}
          onPress={press}
          busy={cmd.busy !== null}
          hint={a.note || undefined}
        />
      ) : null}
      {a.note && a.kind !== "CONFIRM_RULE" && !outcome ? <Body muted>{a.note}</Body> : null}
      {result}
      {cmd.error ? <ErrorNote error={cmd.error} /> : null}
    </View>
  );
}

function Outcome({ o, name }: { o: AskOutcome; name: Names }) {
  switch (o.kind) {
    case "run":
      return <RunResult res={o.res} />;
    case "approve":
      return <ApproveResultView res={o.res} name={name} />;
    case "pause":
      return <Body live>Paused. No new simulated orders are sent. Pause receipt {o.receipt}.</Body>;
    case "resume":
      return <Body live>Resumed. Rules are checked again at the next daily check.</Body>;
    case "receipt":
      return <ReceiptView rec={o.rec} name={name} />;
  }
}

function RunResult({ res }: { res: PracticeRunResult }) {
  return (
    <Card tone="moss">
      <Text style={s.h3}>Practice run finished</Text>
      <Row label="Sessions" value={`${res.sessions}`} sub={`${res.from.date} → ${res.to.date}`} />
      <Row label="Practice value after the run" value={money(res.value_cad)} />
      {res.activity.slice(0, 8).map((x) => (
        <Row key={x.seq} label={x.summary} value="" sub={`${x.kind.replaceAll("_", " ").toLowerCase()} · ${fmtTime(x.at)}`} />
      ))}
      {res.activity.length > 8 ? <Body muted>…and {res.activity.length - 8} more ledger events.</Body> : null}
      <Row label="Real orders sent" value={String(res.real_orders_sent)} sub={`Evidence: ${res.evidence.toLowerCase()}`} />
      <Row label="Activity receipt" value={res.receipt_id} />
    </Card>
  );
}

function ApproveResultView({ res, name }: { res: ApproveResult; name: Names }) {
  return (
    <Card tone="moss">
      <Text style={s.h3}>Approved in Practice</Text>
      <Row label="Proposal status" value={res.status.replaceAll("_", " ").toLowerCase()} sub={res.authoritative ? `Read back from ${res.authoritative}` : undefined} />
      {(res.orders ?? []).map((o: Order) => (
        <Row
          key={o.order_id}
          label={`${o.side === "SELL" ? "Sell" : "Buy"} ${name(o.instrument_id)}`}
          value={o.status.replaceAll("_", " ").toLowerCase()}
          sub={`${o.order_id} · ${o.quantity ? `${o.quantity} units` : `${o.currency} ${o.notional}`} · simulated`}
        />
      ))}
      {res.policy.length ? <Body muted>Policy: {res.policy.map((p) => p[0]).join(", ")}</Body> : null}
    </Card>
  );
}

function ReceiptView({ rec, name }: { rec: ReceiptRecord; name: Names }) {
  const chosen = rec.body.chosen as { action: string; instrument_id: string | null } | undefined;
  return (
    <Card>
      <Text style={s.h3}>Receipt {rec.receipt_id}</Text>
      <Row label="Kind" value={rec.kind} />
      <Row label="Integrity" value={rec.integrity === "VERIFIED" ? "Verified" : "Mismatch"} sub={`sha256 ${rec.body_sha256.slice(0, 16)}…`} />
      <Row label="Recorded" value={fmtTime(rec.created_at)} />
      {chosen ? <Row label="Decision recorded" value={chosen.action === "HOLD" ? "Hold cash" : `Buy ${name(chosen.instrument_id)}`} /> : null}
      <Body muted>Receipts are append-only: the service refuses to change or delete them.</Body>
    </Card>
  );
}

const bubble = {
  me: {
    alignSelf: "flex-end" as const,
    backgroundColor: color.biscuit,
    borderRadius: 14,
    paddingHorizontal: space(4),
    paddingVertical: space(3),
    marginVertical: space(2),
    maxWidth: "85%" as const,
  },
  meText: { fontFamily: font.serif, fontSize: 17, color: color.ink },
  reply: { borderLeftWidth: 2, borderLeftColor: color.plum, paddingLeft: space(3), marginVertical: space(2) },
  chip: {
    borderWidth: 1,
    borderColor: color.rule,
    borderRadius: 999,
    paddingHorizontal: space(3),
    minHeight: TOUCH,
    justifyContent: "center" as const,
  },
  chipText: { fontFamily: font.sans, fontSize: 14, color: color.plum },
  inputRow: { flexDirection: "row" as const, gap: 8, alignItems: "center" as const },
  send: {
    width: TOUCH + 4,
    height: TOUCH + 4,
    borderRadius: 4,
    backgroundColor: color.plum,
    alignItems: "center" as const,
    justifyContent: "center" as const,
  },
};
