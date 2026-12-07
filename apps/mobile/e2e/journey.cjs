// End-to-end: the Foldmark web build driven in Chromium against a running Practice API.
// Usage: node e2e/journey.cjs [appUrl] [shotDir]
// Requires: `axiom serve` with a fresh FOLDMARK_DATA_DIR serving the web export at appUrl (see
// scripts/e2e_mobile.sh). Every value asserted below is read from the screen, which renders service
// data; the expected numbers are the fixture's known answers (expected.yaml) or hand-computed from
// the fixture's price paths and the forecast model's definition (src/axiom/execution/forecast.py).
const { chromium } = require("playwright");
const fs = require("fs");

const APP = process.argv[2] || "http://127.0.0.1:8787";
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
  await text("No forecast yet").waitFor();
  check(true, "before session 21 the forecast panel says there is no forecast yet, not an invented one");
  await shot("portfolio-no-forecast");

  // The background engine: heartbeat on Today, then autoplay moves the clock without a click.
  const session = (k) => page.getByText(`${k} of 65`, { exact: true });
  await page.getByRole("tab", { name: "Today" }).click();
  await text("Background engine running").waitFor({ timeout: 15000 });
  check(await session(3).isVisible(), "Today shows session 3 of 65 before autoplay");
  await page.getByRole("radio", { name: "One session every 5 seconds" }).click();
  await btn("Start playing").click();
  await text("Playing: one session every 5 s").waitFor();
  await text("Play the market automatically").scrollIntoViewIfNeeded();
  await shot("autoplay-on");
  await session(4).waitFor({ timeout: 20000 });
  check(true, "autoplay advanced the market to session 4 with no click (background engine)");
  await btn("Stop playing").click();
  await text("Last stopped: stopped by you").waitFor();
  await shot("autoplay-stopped");

  for (let k = 5; k <= 22; k++) {
    await btn("Advance one session").click();
    await session(k).waitFor();
  }
  check(true, "advanced to session 22 (index 21): the forecast model now has 21 closes");
  await page.getByRole("tab", { name: "Portfolio" }).click();
  await text("Illustrative model · not validated").waitFor();
  await text("Forecast ranges").scrollIntoViewIfNeeded();
  // Flat US fund: sd hits the 0.5%/session floor; 80% range = +/-1.2815516 x 0.005 x sqrt(20) = +/-2.9%
  check(await page.getByLabel(/^Sample US ETF: 80% range −2\.9% to \+2\.9%, median 0\.0%, expected after costs −0\.20%, held$/).isVisible(),
    "20-session forecast for the US fund: 80% range −2.9% to +2.9%, after costs −0.20% (two FX fees)");
  check(await text("No 20-session forecast has reached its date yet.").isVisible(), "no 20-session outcome is shown before any has matured");
  await shot("forecasts-20");
  await page.getByRole("radio", { name: "1 session ahead" }).click();
  await text("How earlier 1-session forecasts scored").waitFor();
  await text("How earlier 1-session forecasts scored").scrollIntoViewIfNeeded();
  check(await text("outcomes (").isVisible(), "1-session forecasts made at session 21 are scored against session 22's close");
  await shot("forecasts-1");

  check(errors.length === 0, `no page errors (${errors.join("; ")})`);
  await browser.close();
  console.log("journey: all checks passed");
})().catch(async (e) => {
  console.error(e.message || e);
  process.exit(1);
});
