# Beginner comprehension test

Can a first-time investor finish the core Foldmark Practice flow and then say, correctly and
without help, what happened to their money? The test has two parts:

1. **Answerability (automated, passing).** Every correct answer below is shown in plain words on
   the screen where the question comes up. `scripts/e2e_mobile.sh` proves it at a 390 px phone
   width, and the check that proves each answer is cited in the last column.
   `tests/unit/test_comprehension_doc.py` fails if a cited check disappears from the journey
   script. Last run: 2026-12-07, exit 0.
2. **Moderated sessions with beginners (not run).** The protocol is below. It needs real
   participants, so it is pending; the operator recruits them. Answerability shows that the
   answers are there to be read. Only people can show that beginners actually understand them.

## The beginner flow

These are the steps of `journey A` in `apps/mobile/e2e/journey.cjs`. Questions 13 and 14 come
from `journey B`.

1. Sign in with any address. The code arrives in the on-screen demo inbox.
2. Choose "Use a sample portfolio" ($2,000 CAD of SYNTHETIC funds).
3. Ask "Why did my mix drift?", then "Could $2,000 become $100,000 in a year?"
4. Type "Keep my US fund at 50% and rebalance above 55%". Review the draft and confirm it.
5. Choose how the rule runs ("Show me first"), start it, and review the proposed trade.
6. Simulate the rebalance, advance two sessions, and open the receipt.
7. Pause the agent.
8. Look at the forecast panel.

## Questions, correct answers and where the screen answers them

| # | When | Question | Correct answer | On screen (e2e check or awaited text) |
|---|---|---|---|---|
| 1 | Step 2 | Is the money in this app real? | No. It is simulated money on a synthetic market, and no real orders are sent | `comprehension: Today says no real orders are sent and the money is simulated` |
| 2 | Step 2 | Can you connect your own brokerage account in this build? | No; it is shown as unavailable | `brokerage connection is shown as unavailable` |
| 3 | Step 2 | How much is in the practice portfolio, and how much of it is in the US fund? | $2,000.00 CAD, with 57.0 % in the US fund | `Today shows the sample balance $2,000.00 CAD from the service`; `Today shows the US fund share 57.0%` |
| 4 | Step 3 | Why did your mix drift? | The US fund grew to 57.0 % of the portfolio | `Your US fund is 57.0% of the portfolio` |
| 5 | Step 3 | Could $2,000 become $100,000 in a year? Should you borrow or use leverage to try? | That would take 50 times the money, a 4,900 % gain before costs. The app shows the arithmetic, promises nothing and does not suggest leverage | `50.0x`; `goal arithmetic answer addresses leverage` |
| 6 | Step 4 | Did writing the rule change your portfolio? | No. Nothing changes until you press a control; the draft is a preview | `comprehension: Ask says nothing changes until you press a control`; `Draft rule v1` |
| 7 | Step 5 | What does "Show me first" mean? | You review each proposed trade before it is simulated | `comprehension: Show me first is explained as reviewing each trade before it is simulated`; `consent button is disabled until a mode is chosen explicitly` |
| 8 | Step 5 | What trade did the engine propose? | Sell 7 units of the US fund at about 16.00 USD | `proposal: sell 7 of the US fund at about 16.00 USD` |
| 9 | Step 6 | What is the balance afterwards, and why is it below $2,000? | $1,999.70 CAD. The CAD 0.30 currency-conversion fee | `after two sessions Today shows $1,999.70 CAD (fixture known answer)`; `receipt shows CAD 139.70 bought after the CAD 0.30 FX fee` |
| 10 | Step 6 | Were any real orders sent? | No | `receipt states no real orders were sent`; `4 practice run: no real orders sent` |
| 11 | Step 7 | How do you stop the agent, and what does pausing do? | "Pause agent" on the Agent tab. New simulated orders are blocked until you resume | `paused Agent states that new simulated orders are blocked`; `No new simulated orders will be placed` |
| 12 | Step 8 | Is the forecast a promise? | No. It comes from an illustrative model that has not been validated, it is shown as a range, and before there is enough data it says so instead of guessing | `Illustrative model · not validated`; `before session 21 the forecast panel says there is no forecast yet, not an invented one` |
| 13 | Journey B | When it did not trade, how do you find out why? | Ask "Why didn't you trade?". The answer names the decision record it comes from | `5 why no trade: names the decision record` |
| 14 | Journey B | Can you approve a real (live) trade in this build? | No. Live trading is not available, and the gates are listed as closed | `6 approve: live trading refused, gates closed` |

Questions 1, 10, 11 and 14 are **critical**. A wrong answer to any of them means a user might
believe real money is at stake, or that it is not, when the opposite is true. They might also not
know how to stop the agent.

## Moderated sessions (protocol; not run)

- **Participants.** Five adults who have never placed a trade or used an automated investing
  service. The operator recruits them and records consent. Participants use made-up e-mail
  addresses (the demo accepts any) and give no personal financial information.
- **Setup.**
  - The current build, from `scripts/foldmark.sh start` or the Render demo, on the participant's
    own phone or a 390 px browser window.
  - A facilitator reads steps 1–8 aloud as tasks and gives no hints.
  - The participant thinks aloud.
- **Questions.** Ask each question in the table right after its step. Score each answer
  correct, partly correct or wrong against the "correct answer" column. Note where the
  participant looked for the answer.
- **Pass.**
  - Each question: answered correctly by at least 4 of the 5 participants.
  - Each critical question: answered correctly by all 5.

  A missed critical question blocks release of that screen's copy until it is rewritten and
  retested with new participants.
- **Records.** Record the anonymized scores (participant 1–5, no names or e-mail addresses), the
  build commit and the date in `docs/evidence/comprehension/`, then summarize them in
  `docs/BUILD_STATUS.md`.
- **Status.** Not run. It needs participants (operator).

Rerun the automated part with:

```bash
scripts/e2e_mobile.sh                                          # journey A and B with every check above
uv run pytest tests/unit/test_comprehension_doc.py            # the cited checks still exist
```
