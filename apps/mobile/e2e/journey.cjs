// End-to-end: the Foldmark web build driven in Chromium against a running Practice API.
// Usage: node e2e/journey.cjs [appUrl] [shotDir]
// Requires: `uv run axiom serve` on 127.0.0.1:8787 with a fresh FOLDMARK_DATA_DIR, and the web
// export served at appUrl. Every value asserted below is read from the screen, which renders
// service data; the expected numbers are the fixture's known answers (expected.yaml).
const { chromium } = require("playwright");
const fs = require("fs");

const APP = process.argv[2] || "http://127.0.0.1:8081";
const SHOTS = process.argv[3] || "e2e-shots";
const email = `e2e-${Date.now()}@example.com`;

function check(cond, msg) {
  if (!cond) throw new Error("FAILED: " + msg);
  console.log("ok -", msg);
}

(async () => {
  fs.mkdirSync(SHOTS, { recursive: true });
  const browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2 });
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  let n = 0;
  const shot = async (name) => page.screenshot({ path: `${SHOTS}/${String(++n).padStart(2, "0")}-${name}.png`, fullPage: true });
  const btn = (name) => page.getByRole("button", { name, exact: true });
  const text = (t) => page.getByText(t, { exact: false }).first();

  await page.goto(APP);
  await text("Welcome.").waitFor();
  await shot("sign-in");
  await page.getByLabel("Email address").fill(email);
  await btn("Send sign-in code").click();
  await text("Check your inbox.").waitFor();
  await btn("Open demo inbox").click();
  const inbox = await page.getByLabel(/^Demo inbox:/).textContent();
  const code = inbox.match(/\b(\d{6})\b/)[1];
  check(/^\d{6}$/.test(code), "a 6-digit code arrived in the local demo inbox");
  await page.getByLabel("Verification code").fill(code);
  await shot("verify");
  await btn("Verify email").click();
  await text("Try it before you connect.").waitFor();
  check(await text("Unavailable in this build").isVisible(), "brokerage connection is shown as unavailable");
  await shot("choose-start");
  await btn("Use a sample portfolio").click();

  await text("Your sample is ready.").waitFor();
  check(await text("$2,000.00 CAD").isVisible(), "Today shows the sample balance $2,000.00 CAD from the service");
  check(await text("57.0%").isVisible(), "Today shows the US fund share 57.0%");
  await shot("today-start");

  await page.getByRole("tab", { name: "Ask" }).click();
  await btn("Ask: Why did my mix drift?").click();
  await text("Your US fund is 57.0% of the portfolio").waitFor();
  await btn("Ask: Could $2,000 become $100,000 in a year?").click();
  await text("50.0x").waitFor();
  check(await text("leverage").isVisible(), "goal arithmetic answer addresses leverage");
  await btn("Ask: Keep my US fund at 50% and rebalance above 55%").click();
  await text("Draft rule v1").waitFor();
  await shot("ask-draft");
  await btn("Review this rule").click();

  await text("Choose how it runs.").waitFor();
  const start = btn("Start practice rule");
  check(await start.isDisabled(), "consent button is disabled until a mode is chosen explicitly");
  await page.getByRole("radio", { name: /Show me first/ }).click();
  await shot("rule-approval");
  await start.click();

  await text("Practice is running.").waitFor();
  check(await text("Show me first").isVisible(), "Agent shows the rule runs review-first");
  await btn("Check now").click();
  await text("Review a practice rebalance").waitFor();
  check(await text("Sell 7 at about 16.00 USD").isVisible(), "proposal: sell 7 of the US fund at about 16.00 USD");
  await shot("proposal-review");
  await btn("Simulate rebalance").click();
  await text("Rebalance in progress.").waitFor();
  await shot("receipt-pending");

  await page.getByRole("tab", { name: "Today" }).click();
  await text("A rebalance is in progress.").waitFor();
  for (let i = 0; i < 2; i++) {
    await btn("Advance one session").click();
    await text("Moved one session.").waitFor();
    await page.waitForTimeout(300);
  }
  await text("$1,999.70 CAD").waitFor();
  check(true, "after two sessions Today shows $1,999.70 CAD (fixture known answer)");
  await shot("today-after");

  await page.getByRole("tab", { name: "Agent" }).click();
  await text("Simulated orders").waitFor();
  const rebalance = page.getByRole("button", { name: /^REBALANCE decision/ });
  await rebalance.click();
  await text("Your practice rebalance.").waitFor();
  check(await text("Sold · Sample US ETF").isVisible(), "receipt lists the simulated sale");
  check(await text("Bought · Sample Canadian ETF").isVisible(), "receipt lists the simulated purchase");
  check(await text("$139.70 CAD").isVisible(), "receipt shows CAD 139.70 bought after the CAD 0.30 FX fee");
  check(await text("No real orders sent").isVisible(), "receipt states no real orders were sent");
  await shot("receipt");

  await page.getByRole("tab", { name: "Agent" }).click();
  await btn("Pause agent").click();
  await text("Practice is paused.").waitFor();
  await page.getByRole("tab", { name: "Today" }).click();
  await text("No new simulated orders will be placed").waitFor();
  await shot("paused");
  await page.getByRole("tab", { name: "Portfolio" }).click();
  await text("Where your money sits.").waitFor();
  check(await text("Forecast range").isVisible() && await text("Unavailable.").isVisible(), "forecast range is shown as unavailable, not invented");
  await shot("portfolio");

  check(errors.length === 0, `no page errors (${errors.join("; ")})`);
  await browser.close();
  console.log("journey: all checks passed");
})().catch(async (e) => {
  console.error(e.message || e);
  process.exit(1);
});
