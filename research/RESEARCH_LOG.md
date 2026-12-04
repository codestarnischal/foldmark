# Research log (chronological, append-only)

## 2026-12-04 — Session 1 (M0/M1 bootstrap)

**Environment.** Empty workspace; Python 3.13, 4 CPUs, no GPU. Network egress is allow-listed:
the user approved adding fred.stlouisfed.org, www.bankofcanada.ca and mba.tuck.dartmouth.edu.
Stooq was requested and then removed (see below).

**Decisions made without explicit user guidance** (all reversible):
1. *Data source.* Stooq answered with a JavaScript bot-verification page. Circumventing it would
   violate CLAUDE.md §5, so it was dropped. Yahoo was not used (terms). The primary research data
   is the Kenneth French Data Library: survivorship-free, 100 years, includes dividends, but
   **not tradable** — industry portfolios stand in for sector ETFs.
2. *User-Agent.* Dartmouth rejected one custom UA string and FRED timed out on custom UAs. Both
   accept the requests library's default UA, which is what we send: it truthfully names the client.
3. *Universe.* The 12 value-weighted US industries are the primary universe; 10/17/30/48 are
   ingested for later robustness work. Canadian-listed instruments are **not covered** (no
   licence-clean free source found yet).
4. *Investor framing.* CAD investor holding USD assets in a USD account. FX is used for
   reporting only.
5. *Execution.* Decide at the month-end close and fill at the next session's close (lag 1).
   One-way cost is 50 bp before 1999 (hypothetical stock trading; no sector ETFs) and 10 bp from
   1999 (ETF era).
6. *Stack.* pandas rather than Polars/DuckDB for M1 (rationale in ARCHITECTURE.md).

**Data integrity (verified):** see docs/DATA_INTEGRITY.md.
- 9,254 data sessions match the XNYS calendar exactly since 1990.
- DEXCAUS vs BoC noon: p99 relative difference 0.07%.
- Compounded daily vs provider monthly returns: p99 absolute difference 0.10%.

**Literature check** (subagent; doi.org blocked, so statuses are V/S/U): docs/LITERATURE.md.
Moskowitz & Grinblatt's finding that industry momentum is strongest at one month changed the
EXP-0001 primary signal to 12-0 before any evaluation.

**Preregistration.** EXP-0001 and EXP-0002 were committed in 9e61f40 before any strategy was
evaluated on real data.

**Independent pre-run audit.** An adversarial auditor subagent reviewed the code before the first
real-data evaluation. Findings and fixes are recorded below.
