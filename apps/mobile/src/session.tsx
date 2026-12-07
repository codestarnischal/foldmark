// App-wide session and navigation state. The token lives in memory only: reloading the app signs
// the user out (no device storage is used in this demo build).
import React, { createContext, useCallback, useContext, useEffect, useState } from "react";
import { DraftFacts } from "./api";
import type { Tab } from "./ui";

export type Route =
  | { name: "signin" }
  | { name: "verify"; email: string; ticket: string }
  | { name: "start" }
  | { name: "tabs" }
  | { name: "ruleApproval"; draft: DraftFacts }
  | { name: "proposal"; id: string }
  | { name: "receipt"; id: string };

// A chat turn keeps the outcome of each control pressed under it, so a result stays on screen
// after a resize, a tab change or a later answer (in memory only, like the token).
export type ChatTurn = {
  who: "me" | "foldmark";
  text: string;
  reply?: import("./api").AskReply;
  outcomes?: Record<string, import("./api").AskOutcome>;
};

type Session = {
  token: string | null;
  email: string | null;
  route: Route;
  tab: Tab;
  chat: ChatTurn[];
  version: number; // bumped after any state-changing command so screens reload
  signIn: (token: string, email: string, hasAccount: boolean) => void;
  signOut: () => void;
  go: (r: Route) => void;
  back: () => void;
  setTab: (t: Tab) => void;
  setChat: (f: (c: ChatTurn[]) => ChatTurn[]) => void;
  changed: () => void;
};

const Ctx = createContext<Session | null>(null);

export function SessionProvider({ children }: { children: React.ReactNode }) {
  const [token, setToken] = useState<string | null>(null);
  const [email, setEmail] = useState<string | null>(null);
  const [stack, setStack] = useState<Route[]>([{ name: "signin" }]);
  const [tab, setTab] = useState<Tab>("Today");
  const [chat, setChatState] = useState<ChatTurn[]>([]);
  const [version, setVersion] = useState(0);

  const go = useCallback((r: Route) => setStack((st) => [...st, r]), []);
  const back = useCallback(() => setStack((st) => (st.length > 1 ? st.slice(0, -1) : st)), []);
  const value: Session = {
    token,
    email,
    route: stack[stack.length - 1],
    tab,
    chat,
    version,
    signIn: (t, e, hasAccount) => {
      setToken(t);
      setEmail(e);
      setStack([hasAccount ? { name: "tabs" } : { name: "start" }]);
    },
    signOut: () => {
      setToken(null);
      setEmail(null);
      setChatState([]);
      setTab("Today");
      setStack([{ name: "signin" }]);
    },
    go,
    back,
    setTab: (t) => {
      setTab(t);
      setStack([{ name: "tabs" }]);
    },
    setChat: (f) => setChatState(f),
    changed: () => setVersion((v) => v + 1),
  };
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useSession(): Session {
  const s = useContext(Ctx);
  if (!s) throw new Error("SessionProvider missing");
  return s;
}

export function useLoad<T>(fn: (() => Promise<T>) | null, deps: unknown[]) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [loading, setLoading] = useState(true);
  const [n, setN] = useState(0);
  useEffect(() => {
    let live = true;
    if (!fn) return;
    setLoading(true);
    setError(null);
    fn()
      .then((d) => live && setData(d))
      .catch((e) => live && setError(e))
      .finally(() => live && setLoading(false));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, n]);
  return { data, error, loading, reload: () => setN((x) => x + 1) };
}

export function useCommand() {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<unknown>(null);
  async function run<T>(name: string, f: () => Promise<T>): Promise<T | null> {
    setBusy(name);
    setError(null);
    try {
      return await f();
    } catch (e) {
      setError(e);
      return null;
    } finally {
      setBusy(null);
    }
  }
  return { busy, error, run, clear: () => setError(null) };
}
