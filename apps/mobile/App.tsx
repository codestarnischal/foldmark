// Foldmark Practice client. Every figure on screen comes from the Practice API (src/axiom/api);
// nothing is hardcoded from the design mockups. Set EXPO_PUBLIC_API_URL to point at the service.
import { StatusBar } from "expo-status-bar";
import React from "react";
import { SafeAreaView, View } from "react-native";
import { Agent } from "./src/screens/Agent";
import { Ask } from "./src/screens/Ask";
import { ProposalReview, Receipt, RuleApproval } from "./src/screens/Flows";
import { ChooseStart, SignIn, Verify } from "./src/screens/Onboarding";
import { Portfolio } from "./src/screens/Portfolio";
import { Today } from "./src/screens/Today";
import { SessionProvider, useSession } from "./src/session";
import { color } from "./src/theme";
import { Header, Screen, TabBar, useLayout } from "./src/ui";

function WithTabs({ children }: { children: React.ReactNode }) {
  // Today, Ask, Portfolio and Agent stay in reach on every signed-in screen: a bottom tab bar on
  // phones and tablets, the header navigation on desktop (Header nav).
  const { tab, setTab } = useSession();
  const { wide } = useLayout();
  return (
    <View style={{ flex: 1 }}>
      <View style={{ flex: 1 }}>{children}</View>
      {wide ? null : <TabBar tab={tab} onTab={setTab} />}
    </View>
  );
}

function Router() {
  const { route, tab } = useSession();
  switch (route.name) {
    case "signin":
      return <SignIn />;
    case "verify":
      return <Verify email={route.email} ticket={route.ticket} />;
    case "start":
      return <ChooseStart />;
    case "ruleApproval":
      return <WithTabs><RuleApproval draft={route.draft} /></WithTabs>;
    case "proposal":
      return <WithTabs><ProposalReview id={route.id} /></WithTabs>;
    case "receipt":
      return <WithTabs><Receipt id={route.id} /></WithTabs>;
    case "tabs":
      return (
        <WithTabs>
          <Screen>
            <Header mode="Practice" nav />
            {tab === "Today" ? <Today /> : tab === "Ask" ? <Ask /> : tab === "Portfolio" ? <Portfolio /> : <Agent />}
          </Screen>
        </WithTabs>
      );
  }
}

export default function App() {
  return (
    <SessionProvider>
      <SafeAreaView style={{ flex: 1, backgroundColor: color.paper }}>
        <StatusBar style="dark" />
        <Router />
      </SafeAreaView>
    </SessionProvider>
  );
}
