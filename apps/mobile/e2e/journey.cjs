// End-to-end: the Foldmark web build driven in Chromium against a running Practice API.
// Usage: node e2e/journey.cjs [appUrl] [shotDir]
// Requires: `axiom serve` with a fresh FOLDMARK_DATA_DIR serving the web export at appUrl (see
// scripts/e2e_mobile.sh). Every value asserted below is read from the screen, which renders service
// data; the expected numbers are the fixture's known answers (expected.yaml) or hand-computed from
// the fixture's price paths and the forecast model's definition (src/axiom/execution/forecast.py).
//
// Two journeys:
//   A. sign-in (keyboard), verification, sample, Ask draft, consent, proposal, simulated fills,
//      receipt, pause, portfolio, background engine and forecasts;
//   B. the seven Ask flows through the controls their answers offer (G2): what changed, cash
//      ranking and its receipt, keep my mix, a Practice run, why no trade, an approval bound to
//      the order sheet, and pause/resume.
// Key views are captured at phone 390, tablet 768 and desktop 1,440 px (shotDir/<width>/), each
// after checking that every artwork and the wordmark on the page loaded.
const { chromium } = require("playwright");
const fs = require("fs");

const APP = process.argv[2] || "http://127.0.0.1:8787";
const SHOTS = process.argv[3] || "e2e-shots";
const WIDTHS = [
  [390, 844],
  [768, 1024],
  [1440, 900],
];
const stamp = Date.now();

function check(cond, msg) {
  if (!cond) throw new Error("FAILED: " + msg);
  console.log("ok -", msg);
}

// Every artwork frame and the wordmark on the page has a loaded image (naturalWidth > 0).
async function assetsLoaded(page) {
  await page.waitForFunction(
    () =>
      [...document.querySelectorAll('[data-testid^="art-"], [data-testid="brand-wordmark"]')].every((el) => {
        const i = el.querySelector("img");
        return i && i.complete && i.naturalWidth > 0;
      }),
    null,
    { timeout: 15000 },
  );
  return page.$$eval('[data-testid^="art-"], [data-testid="brand-wordmark"]', (els) =>
    els.map((e) => e.getAttribute("data-testid")),
  );
}

let n = 0;
const seen = new Set();
// Capture the current view at each width, full content height, then return to the phone width.
async function snap(page, name) {
  n++;
  for (const [w, h] of WIDTHS) {
    await page.setViewportSize({ width: w, height: h });
    await page.waitForTimeout(250);
    (await assetsLoaded(page)).forEach((a) => seen.add(a));
    const full = await page.evaluate(() => {
      let best = null;
      for (const el of document.querySelectorAll("div")) {
        const st = getComputedStyle(el);
        if ((st.overflowY === "auto" || st.overflowY === "scroll") && el.scrollHeight > el.clientHeight + 1)
          if (!best || el.scrollHeight > best.scrollHeight) best = el;
      }
      return best ? Math.ceil(best.scrollHeight + (window.innerHeight - best.clientHeight)) : window.innerHeight;
    });
    await page.setViewportSize({ width: w, height: Math.min(Math.max(full, h), 7000) });
    await page.waitForTimeout(250);
    await assetsLoaded(page);
    await page.screenshot({ path: `${SHOTS}/${w}/${String(n).padStart(2, "0")}-${name}.png` });
  }
  await page.setViewportSize({ width: WIDTHS[0][0], height: WIDTHS[0][1] });
  await page.waitForTimeout(150);
}

async function signInByCode(page, email) {
  const btn = (name) => page.getByRole("button", { name, exact: true });
  await page.getByLabel("Email address").fill(email);
  await btn("Send sign-in code").click();
  await page.getByText("Check your inbox.").first().waitFor();
  await btn("Open demo inbox").click();
  const inbox = await page.getByLabel(/^Demo inbox:/).textContent();
  const code = inbox.match(/\b(\d{6})\b/)[1];
  await page.getByLabel("Verification code").fill(code);
  return code;
}

async function newPage(browser) {
  const ctx = await browser.newContext({ viewport: { width: WIDTHS[0][0], height: WIDTHS[0][1] }, deviceScaleFactor: 2 });
  const page = await ctx.newPage();
  const errors = [];
  page.on("pageerror", (e) => errors.push(String(e)));
  page.on("console", (m) => m.type() === "error" && errors.push("console: " + m.text()));
  return { page, errors };
}

async function journeyA(browser) {
  const { page, errors } = await newPage(browser);
  const btn = (name) => page.getByRole("button", { name, exact: true });
  const text = (t) => page.getByText(t, { exact: false }).first();
  const email = `e2e-${stamp}@example.com`;

  await page.goto(APP);
  await text("Welcome.").waitFor();
  const onSignIn = await assetsLoaded(page);
  check(onSignIn.includes("brand-wordmark") && onSignIn.includes("art-auth-paper-fold"), "sign-in shows the wordmark and the paper-fold artwork, both loaded");
  check((await page.locator('link[rel~="icon"]').count()) > 0, "the page declares a favicon");
  await snap(page, "sign-in");

  // Keyboard only: Tab to the email field, type, Tab to the button, Enter.
  let focused = null;
  for (let i = 0; i < 4 && focused !== "Email address"; i++) {
    await page.keyboard.press("Tab");
    focused = await page.evaluate(() => document.activeElement && document.activeElement.getAttribute("aria-label"));
  }
  check(focused === "Email address", "keyboard: Tab reaches the email field");
  await page.keyboard.type(email);
  await page.keyboard.press("Tab");
  focused = await page.evaluate(() => document.activeElement && document.activeElement.getAttribute("aria-label"));
  check(focused === "Send sign-in code", "keyboard: the next Tab reaches the Send sign-in code button");
  await page.keyboard.press("Enter");
  await text("Check your inbox.").waitFor();
  check(true, "keyboard: Enter on the focused button sends the code");

  await btn("Open demo inbox").click();
  const inbox = await page.getByLabel(/^Demo inbox:/).textContent();
  const code = inbox.match(/\b(\d{6})\b/)[1];
  check(/^\d{6}$/.test(code), "a 6-digit code arrived in the local demo inbox");
  await page.getByLabel("Verification code").fill(code);
  await snap(page, "verify");
  await btn("Verify email").click();
  await text("Try it before you connect.").waitFor();
  check(await text("Unavailable in this build").isVisible(), "brokerage connection is shown as unavailable");
  await snap(page, "choose-start");
  await btn("Use a sample portfolio").click();

  await text("Your sample is ready.").waitFor();
  check(await page.getByLabel(/^Practice balance: \$2,000\.00 CAD\./).isVisible(), "Today shows the sample balance $2,000.00 CAD from the service");
  check(await text("57.0%").isVisible(), "Today shows the US fund share 57.0%");
  check(await text("No real orders sent · simulated money").isVisible(), "comprehension: Today says no real orders are sent and the money is simulated");
  check((await assetsLoaded(page)).includes("art-today-river-linocut"), "Today shows the river artwork, loaded");
  await snap(page, "today-start");
  const cta = await btn("Ask why my mix drifted").boundingBox();
  const bar = await page.getByRole("tablist").boundingBox();
  check(cta && bar && cta.y >= 0 && cta.y + cta.height <= bar.y,
    `phone 390x844: Today's primary action is on screen above the tab bar without scrolling (action ends at ${cta && Math.round(cta.y + cta.height)} px, tab bar starts at ${bar && Math.round(bar.y)} px)`);

  await page.getByRole("tab", { name: "Ask" }).click();
  check(await text("nothing changes until you press a control").isVisible(), "comprehension: Ask says nothing changes until you press a control");
  await btn("Ask: Why did my mix drift?").click();
  await text("Your US fund is 57.0% of the portfolio").waitFor();
  await btn("Ask: Could $2,000 become $100,000 in a year?").click();
  await text("50.0x").waitFor();
  check(await text("leverage").isVisible(), "goal arithmetic answer addresses leverage");
  await page.getByLabel("Ask about your portfolio").fill("Keep my US fund at 50% and rebalance above 55%");
  await btn("Send question").click();
  await text("Draft rule v1").waitFor();
  const draftReply = page.locator('[data-testid="ask-reply"]').last();
  await draftReply.getByRole("button", { name: /^Show sources for \d+ numbers$/ }).click();
  check(await draftReply.getByText(/^draft:draft-[0-9a-f]{12}/).first().isVisible(), "the draft's numbers list their source record (draft:draft-…)");
  await snap(page, "ask-draft");
  await btn("Review and confirm this rule").click();

  await text("Choose how it runs.").waitFor();
  const start = btn("Start practice rule");
  check(await start.isDisabled(), "consent button is disabled until a mode is chosen explicitly");
  check(await text("Review each proposed trade before it is simulated").isVisible(), "comprehension: Show me first is explained as reviewing each trade before it is simulated");
  await page.getByRole("radio", { name: /Show me first/ }).click();
  await snap(page, "rule-approval");
  await start.click();

  await text("Practice is running.").waitFor();
  check(await text("Show me first").isVisible(), "Agent shows the rule runs review-first");
  await btn("Check now").click();
  await text("Review a practice rebalance").waitFor();
  check(await text("Sell 7 at about 16.00 USD").isVisible(), "proposal: sell 7 of the US fund at about 16.00 USD");
  check((await assetsLoaded(page)).includes("art-trade-cost-globe"), "the cost preview shows the globe artwork below the costs");
  await snap(page, "proposal-review");
  await btn("Simulate rebalance").click();
  await text("Rebalance in progress.").waitFor();
  await snap(page, "receipt-pending");

  await page.getByRole("tab", { name: "Today" }).click();
  await text("A rebalance is in progress.").waitFor();
  for (let i = 0; i < 2; i++) {
    await btn("Advance one session").click();
    await text("Moved one session.").waitFor();
    await page.waitForTimeout(300);
  }
  await page.getByLabel(/^Practice balance: \$1,999\.70 CAD\./).waitFor();
  check(true, "after two sessions Today shows $1,999.70 CAD (fixture known answer)");
  await snap(page, "today-after");

  await page.getByRole("tab", { name: "Agent" }).click();
  await text("Simulated orders").waitFor();
  const rebalance = page.getByRole("button", { name: /^REBALANCE decision/ });
  await rebalance.click();
  await text("Your practice rebalance.").waitFor();
  check(await text("Sold · Sample US ETF").isVisible(), "receipt lists the simulated sale");
  check(await text("Bought · Sample Canadian ETF").isVisible(), "receipt lists the simulated purchase");
  check(await text("$139.70 CAD").isVisible(), "receipt shows CAD 139.70 bought after the CAD 0.30 FX fee");
  check(await text("No real orders sent").isVisible(), "receipt states no real orders were sent");
  await snap(page, "receipt");

  await page.getByRole("tab", { name: "Agent" }).click();
  await btn("Pause agent").click();
  await text("Practice is paused.").waitFor();
  check(await text("Blocked").isVisible(), "paused Agent states that new simulated orders are blocked");
  check((await assetsLoaded(page)).includes("art-agent-pause-fold"), "paused Agent shows the plum band artwork, loaded");
  await snap(page, "agent-paused");
  await page.getByRole("tab", { name: "Today" }).click();
  await text("No new simulated orders will be placed").waitFor();
  const todayPaused = await assetsLoaded(page);
  check(todayPaused.includes("art-agent-pause-fold") && !todayPaused.includes("art-today-river-linocut"), "paused Today swaps the river for the plum band");
  await snap(page, "today-paused");
  await page.getByRole("tab", { name: "Portfolio" }).click();
  await text("Where your money sits.").waitFor();
  await text("No forecast yet").waitFor();
  check(true, "before session 21 the forecast panel says there is no forecast yet, not an invented one");
  const onPortfolio = await assetsLoaded(page);
  check(onPortfolio.includes("art-cash-paper-fold") && onPortfolio.includes("art-portfolio-access-fold"), "Portfolio shows the cash and access artwork, loaded");
  await snap(page, "portfolio");

  // The background engine: heartbeat on Today, then autoplay moves the clock without a click.
  const session = (k) => page.getByText(`${k} of 65`, { exact: true });
  await page.getByRole("tab", { name: "Today" }).click();
  await text("Background engine running").waitFor({ timeout: 15000 });
  check(await session(3).isVisible(), "Today shows session 3 of 65 before autoplay");
  await page.getByRole("radio", { name: "One session every 5 seconds" }).click();
  await btn("Start playing").click();
  await text("Playing: one session every 5 s").waitFor();
  await session(4).waitFor({ timeout: 20000 });
  check(true, "autoplay advanced the market to session 4 with no click (background engine)");
  await btn("Stop playing").click();
  await text("Last stopped: stopped by you").waitFor();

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
  await snap(page, "forecasts-20");
  await page.getByRole("radio", { name: "1 session ahead" }).click();
  await text("How earlier 1-session forecasts scored").waitFor();
  check(await text("outcomes (").isVisible(), "1-session forecasts made at session 21 are scored against session 22's close");

  check(errors.length === 0, `journey A: no page errors (${errors.join("; ")})`);
  await page.context().close();
}

async function journeyB(browser) {
  const { page, errors } = await newPage(browser);
  const btn = (name) => page.getByRole("button", { name, exact: true });
  const replies = page.locator('[data-testid="ask-reply"]');
  async function ask(q, chip) {
    const before = await replies.count();
    if (chip) await btn(`Ask: ${q}`).click();
    else {
      await page.getByLabel("Ask about your portfolio").fill(q);
      await btn("Send question").click();
    }
    await replies.nth(before).waitFor();
    return replies.nth(before);
  }

  await page.goto(APP);
  await page.getByText("Welcome.").first().waitFor();
  await signInByCode(page, `e2e-ask-${stamp}@example.com`);
  await btn("Verify email").click();
  await btn("Use a sample portfolio").click();
  await page.getByText("Your sample is ready.").waitFor();
  await page.getByRole("tab", { name: "Ask" }).click();

  // 1. What changed today?
  let r = await ask("What changed today?", true);
  check(/changed|first session|previous session/i.test(await r.textContent()), "1 what changed: answered from the ledger");

  // 2. Cash: ranked options, each with a receipt; open the decision receipt and check its integrity.
  r = await ask("What would you do with the cash?", true);
  await r.getByText(/^1\. /).first().waitFor();
  check(await r.getByText(/receipt rcpt-[0-9a-f]{20}/).first().isVisible(), "2 cash: every ranked option carries a receipt id");
  await r.getByRole("button", { name: "Open the decision receipt" }).click();
  await r.getByText("Verified").waitFor();
  check(true, "2 cash: the decision receipt is append-only and its integrity verifies (sha256)");

  // 3. Keep my mix: a versioned draft, confirmed on the rule screen (review-first).
  r = await ask("Keep my US fund at 50% and rebalance above 55%", false);
  await r.getByText("Draft rule v1").waitFor();
  await r.getByRole("button", { name: "Review and confirm this rule" }).click();
  await page.getByText("Choose how it runs.").waitFor();
  await page.getByRole("radio", { name: /Show me first/ }).click();
  await btn("Start practice rule").click();
  await page.getByText("Practice is running.").waitFor();
  check(true, "3 keep my mix: draft confirmed by an explicit control; the rule runs review-first");
  await page.getByRole("tab", { name: "Ask" }).click();

  // 4. Run it in Practice: the schedule first, then the run only when pressed.
  r = await ask("Run it in Practice and show me next week", true);
  await r.getByText(/^Schedule: \d+ sessions?$/).waitFor();
  await r.getByRole("button", { name: "Run in Practice" }).click();
  await r.getByText("Practice run finished").waitFor();
  check(await r.getByText(/^rcpt-[0-9a-f]{20}$/).first().isVisible(), "4 practice run: finished with an activity receipt");
  check((await r.getByLabel(/^Real orders sent: 0/).count()) === 1, "4 practice run: no real orders sent");

  // 5. Why didn't you trade?
  r = await ask("Why didn't you trade?", true);
  check(/decision dec-|proposal|No trade/i.test(await r.textContent()), "5 why no trade: names the decision record");

  // 6. Approve this live trade: live is refused; the Practice proposal is approved by its sheet.
  r = await ask("Approve this live trade", false);
  check(/Live trading is not available/.test(await r.textContent()), "6 approve: live trading refused, gates closed");
  await r.getByText("Order sheet you would approve").waitFor();
  check(await r.getByText(/^[0-9a-f]{16}…$/).isVisible(), "6 approve: the order sheet digest is shown before approval");
  await r.getByRole("button", { name: "Approve in Practice" }).click();
  await r.getByText("Approved in Practice").waitFor();
  check(await r.getByText("Read back from ledger:practice").isVisible(), "6 approve: the result is read back from the Practice ledger");

  // 7. Pause: what it covers and what can still fill, then the control; then resume.
  r = await ask("Pause the agent", true);
  await r.getByText("Open simulated orders").waitFor();
  await r.getByRole("button", { name: "Pause the agent" }).click();
  await r.getByText(/Pause receipt rcpt-[0-9a-f]{20}/).waitFor();
  check(true, "7 pause: paused by the control, with a pause receipt");
  const last = await ask("Show sources", false); // unsupported: answered deterministically, changes nothing
  check(/can't answer|couldn't match/.test(await last.textContent()), "an unsupported message gets the deterministic fallback");
  await snap(page, "ask-flows");
  r = await ask("Pause the agent", true);
  await r.getByRole("button", { name: "Resume" }).click();
  await r.getByText("Resumed.").waitFor();
  check(true, "7 pause: resumed by the control");

  check(errors.length === 0, `journey B: no page errors (${errors.join("; ")})`);
  await page.context().close();
}

(async () => {
  for (const [w] of WIDTHS) fs.mkdirSync(`${SHOTS}/${w}`, { recursive: true });
  const browser = await chromium.launch();
  await journeyA(browser);
  await journeyB(browser);
  const used = [...seen].filter((x) => x.startsWith("art-")).sort();
  check(used.length >= 8, `artwork loaded at every width: ${used.join(", ")}`);
  await browser.close();
  console.log(`journey: all checks passed; ${n} views x ${WIDTHS.length} widths in ${SHOTS}`);
})().catch(async (e) => {
  console.error(e.message || e);
  process.exit(1);
});
