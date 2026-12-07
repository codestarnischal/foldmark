// Sign in / sign up (one passwordless flow), email verification, and the starting point.
import React, { useState } from "react";
import { Text, View } from "react-native";
import { api, ApiError } from "../api";
import { useCommand, useSession } from "../session";
import { color, space } from "../theme";
import {
  Art,
  Body,
  Button,
  Card,
  Columns,
  Divider,
  ErrorNote,
  Eyebrow,
  Field,
  Header,
  Pill,
  Screen,
  Title,
  s,
  useLayout,
} from "../ui";

export function SignIn() {
  const { go } = useSession();
  const [email, setEmail] = useState("");
  const cmd = useCommand();
  const valid = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim());
  async function send() {
    const r = await cmd.run("send", () => api.requestCode(email.trim()));
    if (r) go({ name: "verify", email: email.trim(), ticket: r.demo_ticket ?? "" });
  }
  const L = useLayout();
  // Desktop: headline and folded paper on the left, the real email-code form on the right.
  // Phones: headline, then the fold, then the form.
  const intro = (
    <View>
      <Title display>Welcome.</Title>
      <Body style={L.wide ? { fontSize: 19, lineHeight: 28, maxWidth: 500 } : undefined}>
        Sign in or create your account with your email. We'll send you a 6-digit code; there is no password.
      </Body>
      <Art name="auth-paper-fold" bleed={56} />
    </View>
  );
  const form = (
    <View>
      <Field
        label="Email address"
        value={email}
        onChangeText={setEmail}
        placeholder="you@example.com"
        autoCapitalize="none"
        autoComplete="email"
        keyboardType="email-address"
        inputMode="email"
        onSubmitEditing={valid ? send : undefined}
      />
      <Body muted style={{ marginTop: -space(2) }}>
        This is a demo: codes appear in an on-screen demo inbox, not by email. Any made-up address works, so there is no
        need to use your real one.
      </Body>
      <Button label="Send sign-in code" onPress={send} disabled={!valid} busy={cmd.busy === "send"} />
      {cmd.error ? <ErrorNote error={cmd.error} /> : null}
      <Divider />
      <Body muted>
        Foldmark Practice uses simulated money on a synthetic market. It never asks for your brokerage password and
        cannot place real trades.
      </Body>
    </View>
  );
  return (
    <Screen>
      <Header />
      <Columns left={intro} right={form} ratio={[1.2, 1]} align="center" divider />
    </Screen>
  );
}

export function Verify({ email, ticket: first }: { email: string; ticket: string }) {
  const { back, signIn } = useSession();
  const [code, setCode] = useState("");
  const [ticket, setTicket] = useState(first);
  const [inbox, setInbox] = useState<string | null>(null);
  const cmd = useCommand();
  async function verify() {
    const r = await cmd.run("verify", () => api.verify(email, code.trim()));
    if (r) signIn(r.token, email, r.has_practice_account);
  }
  async function resend() {
    const r = await cmd.run("resend", () => api.requestCode(email));
    if (r) {
      setInbox(null);
      setTicket(r.demo_ticket ?? "");
    }
  }
  async function openInbox() {
    const r = await cmd.run("inbox", () => api.demoMailbox(email, ticket));
    if (r) setInbox(r.message ? r.message.body : "No message for this address yet.");
  }
  const locked = cmd.error instanceof ApiError && cmd.error.code === "INVALID_OR_EXPIRED_CODE";
  const L = useLayout();
  const intro = (
    <View>
      <Title display>Check your inbox.</Title>
      <Body style={L.wide ? { fontSize: 19, lineHeight: 28, maxWidth: 500 } : undefined}>
        Enter the 6-digit code sent to {email}. It expires in 10 minutes and works once.
      </Body>
      {/* The printer's mark sits between the instructions and the code field. */}
      <Art name="verification-fold-line" maxWidth={L.wide ? 420 : 486} align={L.wide ? "flex-start" : "center"} />
    </View>
  );
  const form = (
    <View>
      <Field
        label="Verification code"
        value={code}
        onChangeText={(t) => setCode(t.replace(/\D/g, "").slice(0, 6))}
        placeholder="000000"
        keyboardType="number-pad"
        inputMode="numeric"
        autoComplete="one-time-code"
        maxLength={6}
        onSubmitEditing={code.length === 6 ? verify : undefined}
      />
      <Button label="Verify email" kind="dark" onPress={verify} disabled={code.length !== 6} busy={cmd.busy === "verify"} />
      {cmd.error ? <ErrorNote error={cmd.error} /> : null}
      {locked ? <Body muted>After 5 wrong attempts the code is locked; send a new one.</Body> : null}
      <View style={{ flexDirection: "row", justifyContent: "space-between" }}>
        <Button label="Send a new code" kind="link" onPress={resend} busy={cmd.busy === "resend"} />
        <Button label="Change email" kind="link" onPress={back} />
      </View>
      <Card tone="biscuit">
        <Pill text="Demo build" tone="plum" />
        <Body style={{ marginTop: space(2) }}>
          This build does not send real email. Codes go to a local demo inbox on the Foldmark service, which is
          disabled outside the demo environment.
        </Body>
        <Button label="Open demo inbox" kind="secondary" onPress={openInbox} busy={cmd.busy === "inbox"} />
        {inbox ? (
          <Text style={[s.body, { fontFamily: "monospace", color: color.ink }]} accessibilityLabel={`Demo inbox: ${inbox}`}>
            {inbox}
          </Text>
        ) : null}
      </Card>
    </View>
  );
  return (
    <Screen>
      <Header onBack={back} />
      <Columns left={intro} right={form} ratio={[1.2, 1]} align="center" divider />
    </Screen>
  );
}

export function ChooseStart() {
  const { setTab, changed, token } = useSession();
  const cmd = useCommand();
  async function sample() {
    const r = await cmd.run("sample", () => api.startSample(token!));
    if (r) {
      changed();
      setTab("Today");
    }
  }
  const L = useLayout();
  const start = (
    <View>
      <Eyebrow>Getting started</Eyebrow>
      <Title display>Try it before you connect.</Title>
      <Body style={L.wide ? { fontSize: 19, lineHeight: 28, maxWidth: 520 } : undefined}>
        Start with a sample portfolio: CAD 2,000 split between a sample US ETF and a sample Canadian ETF.
      </Body>
      {/* The leaf boat sits between the explanation and the sample action. */}
      <Art name="sample-leaf-boat" maxWidth={L.wide ? 500 : 536} bleed={56} />
      <Button label="Use a sample portfolio" onPress={sample} busy={cmd.busy === "sample"} />
      {cmd.error ? <ErrorNote error={cmd.error} /> : null}
    </View>
  );
  const broker = (
    <View style={L.wide ? undefined : { marginTop: space(6), borderTopWidth: 1, borderTopColor: color.rule, paddingTop: space(4) }}>
      <Text style={s.h3}>Connect my brokerage</Text>
      <Body muted>
        Unavailable in this build. A view-only connection needs an approved provider and its authorised scopes.
        Foldmark will never ask for your brokerage password or for permission to move money.
      </Body>
      <Pill text="Not available" tone="ink" />
    </View>
  );
  return (
    <Screen>
      <Header />
      <Columns left={start} right={broker} ratio={[1.4, 1]} align="center" divider />
    </Screen>
  );
}
