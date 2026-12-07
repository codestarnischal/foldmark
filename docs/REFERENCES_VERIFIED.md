# External references checked for the production build (2026-12-07)

**Method.** The build container's network allows only package registries and the Render API, so
documentation sites could not be fetched directly. Each fact below comes from web-search
excerpts quoting the named page, gathered on 2026-12-07. A fact marked *unconfirmed* was not
found in the excerpts and must be checked on the page before it is relied on. Nothing here is
legal advice.

## Transport and signatures

| Reference | What was confirmed | Used for |
|---|---|---|
| RFC 10024, "Post-Quantum Traditional (PQ/T) Hybrid Key Agreement Mechanisms for TLS 1.3" — https://www.rfc-editor.org/rfc/rfc10024.html | Proposed Standard, August 2026 (Kwiatkowski, Kampanakis, Westerbaan, Stebila). Defines X25519MLKEM768, SecP256r1MLKEM768 and SecP384r1MLKEM1024. X25519MLKEM768 client share is 1216 bytes (1184 ML-KEM + 32 X25519); shared secret 64 bytes with the ML-KEM part first. Servers MUST run the FIPS 203 §7.2 encapsulation-key check and abort with illegal_parameter on failure. Framework: RFC 9954 | `axiom.security.pqtls`, docs/SECURITY.md |
| NIST FIPS 203 (ML-KEM) and FIPS 204 (ML-DSA) — csrc.nist.gov | Not re-read in this run (host blocked). ML-DSA-65 signature length 3309 bytes is confirmed by the AWS KMS material below and observed from pyca/cryptography | signing |
| AWS KMS ML-DSA — https://docs.aws.amazon.com/kms/latest/developerguide/mldsa.html; AWS Security Blog "How to create post-quantum signatures using AWS KMS and ML-DSA"; What's New 2025-06 | Key specs ML_DSA_44/65/87, key usage SIGN_VERIFY, signing algorithm ML_DSA_SHAKE_256. RAW message type up to 4 KB; larger messages use EXTERNAL_MU (64-byte μ per FIPS 204 §6.2), which is not HashML-DSA. RAW and EXTERNAL_MU signatures are identical for the same message and key. ML-DSA-65: public key 1952 B, signature 3309 B. Keys live in FIPS 140-3 Level 3 HSMs | `KmsMLDSASigner`, Terraform `aws_kms_key` |
| CloudFront viewer protocols — https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/secure-connections-supported-viewer-protocols-ciphers.html; What's New 2025-09 | Hybrid PQ key establishment (X25519MLKEM768, SecP256r1MLKEM768) is automatic for viewer connections over TLS 1.3 under all security policies; TLS 1.2 cannot use it. `TLSv1.3_2025` is a TLS 1.3-only policy. Origin-side PQ: *unconfirmed* | edge hop in the per-hop matrix |
| ALB security policies — https://docs.aws.amazon.com/elasticloadbalancing/latest/application/describe-ssl-policies.html; What's New 2025-11-21 | Opt-in PQ policies with suffix `-PQ-2025-09`; AWS recommends `ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09` or `ELBSecurityPolicy-TLS13-1-2-FIPS-PQ-2025-09`. Groups SecP256r1MLKEM768, SecP384r1MLKEM1024, X25519MLKEM768; classical clients still accepted. CLI/CloudFormation default stays `ELBSecurityPolicy-2016-08`, so the policy must be set explicitly. Connection logs show which key exchange was used. ALB-to-target PQ: *unconfirmed* | Terraform listener |
| Fargate regions — https://docs.aws.amazon.com/AmazonECS/latest/developerguide/AWS_Fargate-Regions.html | Linux containers on Fargate are supported in ca-central-1 (since December 2018). Per-feature availability (Spot, ARM64, ECS Exec) *unconfirmed* | region choice |
| S3 Object Lock, Azure Front Door key-exchange policy | *unconfirmed* in this run | Object Lock stays disabled until approved; Azure is out of scope |

## Data and brokers

| Reference | What was confirmed | Used for |
|---|---|---|
| Bank of Canada daily exchange rates and Valet API — https://www.bankofcanada.ca/rates/exchange/daily-exchange-rates/, https://www.bankofcanada.ca/valet-api-how-to/, https://www.bankofcanada.ca/terms/ | Daily average rates are published once each business day **by 16:30 ET** (may be delayed in extraordinary conditions). Rates are **indicative**, for statistical and analytical purposes, not benchmarks for executing trades, and not guaranteed; source data from Refinitiv. Valet needs no key; users must stay within request limits and not circumvent them; the Bank suggests storing responses rather than re-requesting. The terms page permits free use, copying and distribution subject to exceptions; the exact attribution wording and the exceptions are *unconfirmed* | `axiom.dataplane.providers.boc_fx`: availability 16:30 ET, `INDICATIVE` flag, cached snapshots, display with attribution |
| Tiingo end-of-day API | Field names `adjClose`, `divCash`, `splitFactor` and an `Authorization: Token …` header appear in third-party clients. The official field list, availability time and the free plan's licence (internal use, display, redistribution) are *unconfirmed* | adapter contract only; blocked on the operator's licence and key |
| SnapTrade broker access guide — https://docs.snaptrade.com/docs/broker-access-guide | The guide lists an access level per broker (Read Only, or Read and Trade). Interactive Brokers is listed **Read Only**. Questrade: OAuth, generally available; its access level is *unconfirmed*. Wealthsimple: a bespoke integration using password/PIN authentication in SnapTrade's portal; access level *unconfirmed*. Some brokers require a production-approval step | capability matrix; trading stays off until the per-broker row and approval are confirmed |

## Regulation (for counsel; not legal advice)

| Reference | What was confirmed |
|---|---|
| CSA Staff Notice 31-342 (2015-09-24), guidance for portfolio managers regarding online advice | Registration and conduct requirements under NI 31-103 are "technology neutral"; there is no "online advice" exemption from the normal conditions of registration for a portfolio manager. KYC and suitability obligations are the same as for any portfolio manager. Applicants provide their online KYC questionnaire, investor profiles and model portfolios for pre-registration review. Approved platforms keep registered advising representatives involved in decisions. Current status not re-confirmed |
| CSA Staff Notice and Consultation 11-348 (2024-12-05), securities laws and AI systems in capital markets | Explains how existing securities law applies to AI use; AI-related disclosure must be fair, balanced and not misleading; recommends governance, risk management and supervisory controls; firms remain accountable for outsourced functions; guidance reflects AI "in its current state". The notice's text on explainability was not read |
