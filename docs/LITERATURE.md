# Literature register (verification status)

Verification performed 2026-12-04 by an independent literature subagent. Direct publisher/DOI
resolution was **blocked by this environment's network policy**, so statuses are:
**V** = DOI and pages seen on a publisher/author page surfaced via search; **S** = DOI seen only in
secondary indexes; **U** = unverified. Re-verify S/U items when doi.org/Crossref are reachable.

| # | Reference | DOI / ID | Status | Relevance |
|---|---|---|---|---|
| 1 | Jegadeesh & Titman (1993) J. Finance 48(1):65–91 | 10.1111/j.1540-6261.1993.tb04702.x | V | Stock momentum 3–12 months |
| 2 | Moskowitz & Grinblatt (1999) J. Finance 54(4):1249–1290 | 10.1111/0022-1082.00146 | S | Industry momentum; strongest at 1-month horizon (abstract). Sample period U |
| 3 | Moskowitz, Ooi & Pedersen (2012) JFE 104(2):228–250 | 10.1016/j.jfineco.2011.11.003 | V | Time-series momentum |
| 4 | Asness, Moskowitz & Pedersen (2013) J. Finance 68(3):929–985 | 10.1111/jofi.12021 | V | Value & momentum across asset classes |
| 5 | Faber (2007) J. Wealth Mgmt 9(4):69–79; SSRN 962461 | journal DOI U | V (SSRN) | 10-month MA timing |
| 6 | McLean & Pontiff (2016) J. Finance 71(1):5–32 | 10.1111/jofi.12365 | V | 26% lower OOS, 58% lower post-publication |
| 7 | Daniel & Moskowitz (2016) JFE 122(2):221–247 | 10.1016/j.jfineco.2015.12.002 | S | Momentum crashes |
| 8 | Bailey & López de Prado (2014) JPM 40(5):94–107 | 10.3905/jpm.2014.40.5.094 | V (formula form via secondary) | Deflated Sharpe ratio |
| 9 | Bailey & López de Prado (2012) J. Risk 15(2):3–44 | SSRN 10.2139/ssrn.1821643 | V (SSRN) | Probabilistic Sharpe ratio |
| 10 | Bailey, Borwein, López de Prado & Zhu (2017) J. Comp. Finance 20(4):39–69 | 10.21314/JCF.2016.322 | V | PBO / CSCV |
| 11 | Politis & Romano (1994) JASA 89(428):1303–1313 | 10.1080/01621459.1994.10476870 | S | Stationary bootstrap |
| 12 | Politis & White (2004) Econometric Reviews 23(1):53–70; correction Patton, Politis & White (2009) 28(4):372–375 | 10.1081/ETC-120028836 (S); 10.1080/07474930802459016 (V) | S/V | Block length selection |
| 13 | Ledoit & Wolf (2004) J. Multivariate Anal. 88(2):365–411 | 10.1016/S0047-259X(03)00096-4 | V | Covariance shrinkage (M3) |
| 14 | Newey & West (1987) Econometrica 55(3):703–708 | JSTOR 1913610 | V (JSTOR) | HAC |
| 15 | White (2000) Econometrica 68(5):1097–1126; Hansen (2005) JBES 23(4):365–380 | 10.1111/1468-0262.00152; 10.1198/073500105000000063 | V | Reality check / SPA (M2+) |
| 16 | Harvey, Liu & Zhu (2016) RFS 29(1):5–68 | 10.1093/rfs/hhv059 | V | t > 3 hurdle for new factors |
| 17 | Kelly (1956) Bell Syst. Tech. J. 35(4):917–926 | 10.1002/j.1538-7305.1956.tb03809.x | V | Growth-optimal betting |
| 18 | Jones (2002) "A Century of Stock Market Liquidity and Trading Costs", WP | SSRN 313681 | V (SSRN); cost figures secondary | Historical costs (≈0.8% one-way avg 1925–2000, <0.5% after 1991 — secondary) |
| 19 | Gneiting & Raftery (2007) JASA 102(477):359–378 | 10.1198/016214506000001437 | S | Proper scoring rules (M3) |
| 20 | Novy-Marx (2012) JFE 103(3):429–453 | DOI U | V (details) | Intermediate-horizon momentum |

### Notes that changed our design (recorded before any evaluation)
1. Moskowitz & Grinblatt report industry momentum strongest at one month; hence EXP-0001's primary
   signal is 12-0 (no skip) and 12-1 is a sensitivity variant.
2. McLean & Pontiff's ~58% post-publication decay sets a low prior for post-1999 effects.
3. French data are rebuilt monthly; every run records raw snapshot hashes and the CRSP vintage.
