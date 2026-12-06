// Foldmark design tokens (design/README.md). Values are the approved palette; type uses
// platform serif and sans stacks until a licensed font is bundled (font rights unverified).
import { Platform } from "react-native";

export const color = {
  paper: "#F7F3EA",
  ink: "#29232D",
  plum: "#73293D",
  ribbon: "#A83D32",
  moss: "#546550",
  biscuit: "#E9DECE",
  rule: "#D9D0C0",
  muted: "#5E5560", // secondary text on paper: 6.6:1 contrast
  white: "#FFFFFF",
};

export const font = {
  serif: Platform.select({
    ios: "Georgia",
    android: "serif",
    default: "Georgia, 'Times New Roman', serif",
  }),
  sans: Platform.select({
    ios: "System",
    android: "sans-serif",
    default: "system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif",
  }),
};

export const space = (n: number) => n * 4;

// Minimum touch target (design/README.md: at least 44 points).
export const TOUCH = 44;
