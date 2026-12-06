// Ask Foldmark: deterministic, typed answers from the service. Chat can only read or draft;
// a draft changes nothing until the user confirms it on the rule screen.
import React, { useState } from "react";
import { Pressable, Text, TextInput, View } from "react-native";
import { api, AskReply, DraftFacts } from "../api";
import { useCommand, useSession } from "../session";
import { color, font, space, TOUCH } from "../theme";
import { Body, Button, Card, ErrorNote, fmtParam, Row, s, Sources, Title } from "../ui";

const SUGGESTIONS = [
  "Why did my mix drift?",
  "Keep my US fund at 50% and rebalance above 55%",
  "Could $2,000 become $100,000 in a year?",
  "What do you see in the market?",
  "How do I pause?",
];

export function Ask() {
  const { token, chat, setChat, go } = useSession();
  const [text, setText] = useState("");
  const cmd = useCommand();

  async function send(message: string) {
    const m = message.trim();
    if (!m) return;
    setText("");
    setChat((c) => [...c, { who: "me", text: m }]);
    const r = await cmd.run("ask", () => api.ask(token!, m));
    if (r) setChat((c) => [...c, { who: "foldmark", text: r.answer, reply: r }]);
  }

  return (
    <View>
      <Title>Ask Foldmark</Title>
      {chat.length === 0 ? (
        <Body muted>
          Answers come from the Practice engine's own records, with sources. Try one of these:
        </Body>
      ) : null}
      {chat.map((t, i) =>
        t.who === "me" ? (
          <View key={i} style={bubble.me} accessible accessibilityLabel={`You asked: ${t.text}`}>
            <Text style={bubble.meText}>{t.text}</Text>
          </View>
        ) : (
          <Reply key={i} r={t.reply!} onReview={(d) => go({ name: "ruleApproval", draft: d })} />
        ),
      )}
      {cmd.busy ? <Body muted>Foldmark is checking…</Body> : null}
      {cmd.error ? <ErrorNote error={cmd.error} /> : null}
      <View style={{ flexDirection: "row", flexWrap: "wrap", gap: 8, marginVertical: space(3) }}>
        {SUGGESTIONS.map((q) => (
          <Pressable
            key={q}
            onPress={() => send(q)}
            accessibilityRole="button"
            accessibilityLabel={`Ask: ${q}`}
            style={bubble.chip}
          >
            <Text style={bubble.chipText}>{q}</Text>
          </Pressable>
        ))}
      </View>
      <View style={bubble.inputRow}>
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
        <Pressable
          onPress={() => send(text)}
          accessibilityRole="button"
          accessibilityLabel="Send question"
          style={bubble.send}
        >
          <Text style={{ color: color.white, fontSize: 18 }}>→</Text>
        </Pressable>
      </View>
    </View>
  );
}

function Reply({ r, onReview }: { r: AskReply; onReview: (d: DraftFacts) => void }) {
  const draft = r.intent === "DRAFT_DRIFT_RULE" && "draft_id" in r.facts ? (r.facts as unknown as DraftFacts) : null;
  const supported = r.intent === "UNSUPPORTED" ? (r.facts.supported as string[]) : null;
  return (
    <View style={bubble.reply} accessible={false}>
      <Text style={s.body} accessibilityLabel={`Foldmark: ${r.answer}`}>
        {r.answer}
      </Text>
      {draft ? (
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
          <Body muted>Mode: {draft.draft.mode}. Review after {draft.draft.expires_after_days} days.</Body>
          <Button label="Review this rule" onPress={() => onReview(draft)} hint="Shows the rule before anything changes" />
        </Card>
      ) : null}
      {supported ? supported.map((q) => <Body key={q} muted>· {q}</Body>) : null}
      <Sources sources={r.sources} />
    </View>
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
