# Data sources, licences and limitations

All sources are free, need no credentials and were verified reachable on 2026-12-04. Terms were
read from the providers' own pages where possible (see docs/LITERATURE.md, Task B notes).

| Source | Datasets | Use | Terms (as verified) | Limitations |
|---|---|---|---|---|
| Kenneth R. French Data Library (Dartmouth) | 10/12/17/30/48-industry daily VW returns; 12-industry monthly; F-F 3 factors daily (Mkt-RF, RF) | Research proxies for sector portfolios; cash (RF); market benchmark | No explicit terms page; files carry "Copyright Eugene F. Fama and Kenneth R. French". Cite the library. | Not tradable; returns rounded to 0.01%; history is **rebuilt monthly** from CRSP (pin vintages — we hash every file); RF source changed 2024-06 (Ibbotson → ICE BofA); returns from CRSP CIZ since 2025; daily files may omit delisting returns; industry = SIC at end of June. |
| FRED (St. Louis Fed) | DEXCAUS (CAD per USD, H.10 noon NY) | CAD reporting | Public domain, citation requested | Published weekly (1–2 week lag) → reporting only; US federal holidays missing (forward-filled ≤ 5 sessions, counted). |
| Bank of Canada Valet | FXUSDCAD (2017-01-03→), IEXE0101 legacy noon (2007-05-01→2017-04-28) | Independent FX cross-check | Attribution required; rates indicative, statistical use; must not circumvent request limits | Different fixings from DEXCAUS (noon vs daily average). |

### Rejected / deferred sources
* **Stooq** — now serves a JavaScript bot-verification challenge (and reportedly requires an API
  key since ~2026-03). Not used; we do not circumvent provider controls. The fetcher refuses
  challenge pages automatically.
* **Yahoo Finance** — terms restrict automated use; not used.
* **Tiingo (free tier)** — US ETFs with adjusted prices/dividends/splits, ~50 req/h, 500
  symbols/month, internal use only; TSX coverage unverified. Requires the user's API key →
  deferred (next step for tradable-ETF validation).
* **TSX/Canadian-listed instruments** — no free, licence-clean daily source identified yet. This
  is an open gap (see ROADMAP).

### Availability-time assumptions
* French daily returns: assumed observable at the session close via a tradable proxy (flag
  `ASSUMED_AVAILABILITY`). The provider itself publishes with a lag of ~1 month.
* DEXCAUS: available 7 days after the fixing (conservative; flag `ASSUMED_AVAILABILITY`).
* BoC FXUSDCAD: 16:30 ET same day; IEXE0101: 12:30 ET.
* Event times use the exchange calendar close where modelled (XNYS from 1926), else nominal
  16:00 ET (flag `NOMINAL_EVENT_TIME`).

### Storage layers
`data/raw/<source>/<dataset>/<sha256>.<ext>` immutable bytes + manifest (URL, retrieval time,
HTTP headers) → `data/normalized/<dataset>/<sha256>.parquet` long table with provenance columns
(`axiom.data.schemas.OBSERVATION_COLUMNS`) → research panels built on demand. `axiom verify-raw`
re-hashes everything. `data/` is git-ignored; reproducibility of a given run requires the raw
snapshot ids recorded in its manifest.
