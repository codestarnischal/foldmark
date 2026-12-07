# Security: per-hop transport, keys, signatures and the acceptance matrix

Scope: the Foldmark Practice service in this repository (SYNTHETIC data, simulated money, no
broker) and the AWS `ca-central-1` design in `docs/CLOUD.md`. This document separates what was
**observed** here from what a provider **documents** and what is **not measured yet**. It makes
no blanket "quantum-proof" claim. Hybrid key establishment protects the confidentiality of one TLS
connection against later decryption. It does not make the server's identity post-quantum, and it
does not protect any other connection on the path.

Rerun everything in this file with:

```bash
uv run axiom security acceptance --json docs/evidence/g3/security-acceptance.json \
  --markdown docs/evidence/g3/security-acceptance.md   # 56 rows, about 3 s, loopback only
uv run axiom security tls                              # the 13 transport scenarios alone
uv run axiom ops restore-drill                         # backup, restore and tampering (7 steps)
uv run axiom security probe HOST                       # a real endpoint; run outside any intercepting proxy
```

## 1. RSA-era assumptions, replaced one requirement at a time

| Requirement | Before | Now | Where | Evidence |
|---|---|---|---|---|
| Confidentiality in transit | ECDHE or RSA key exchange | Hybrid **X25519MLKEM768** (ML-KEM-768, FIPS 203, combined with X25519) on TLS 1.3 wherever both ends support it; hybrid-only on links we control at both ends | Loopback links; AWS edge policies in `docs/CLOUD.md` | Transport rows of the matrix (OpenSSL 3.5.9) |
| Server and workload authentication | RSA-2048 certificates | **Classical ECDSA P-256** certificates (unchanged in kind). Public browsers and ACM have no post-quantum certificates to use. Internal links add mutual TLS with workload certificates and a CRL check | Loopback test PKI; ACM in AWS | mTLS rows of the matrix |
| Key management | Application secrets | AWS KMS customer-managed keys per environment and purpose (design); a local key-encryption key only for tests and the demo | `src/axiom/security/envelope.py` | Keys rows; KMS contract stub in `tests/unit/test_security.py` |
| Data at rest | Disk encryption | Storage encryption with KMS (RDS, S3) plus application-level **AES-256-GCM** envelopes for broker tokens and other secrets, with the tenant, environment, purpose and record bound as associated data | `envelope.py` | Keys rows |
| Signatures on records | None or RSA | **ML-DSA-65** (FIPS 204) over canonical JSON: decision receipts, ledger checkpoints, backup manifests; key lineage pinned to a root key | `src/axiom/security/signing.py`, `audit.py`, `src/axiom/api/ops.py` | Receipts and recovery rows |

Signing and key establishment are different controls. An ML-DSA signature says who vouched for a
record and that it has not changed; it protects no network link. A hybrid handshake protects one
link's traffic; it says nothing about the records it carries.

## 2. Per-hop transport

Status: **observed** = measured by a command in this repository; **documented** = stated by the
provider's current documentation (sources below), not measured by us; **not measured** = needs an
account, endpoint or network path this build does not have.

| # | Hop | Owner | TLS version | Key exchange | Certificate authentication | Policy, fallback | Status |
|---|---|---|---|---|---|---|---|
| 1 | Browser or app → edge (CloudFront) | AWS (edge); Foldmark (policy choice) | 1.3 preferred; 1.2 for old viewers unless `TLSv1.3_2025` is chosen | X25519MLKEM768 when the viewer offers it; classical otherwise | ACM certificate (ECDSA P-256 or RSA-2048), classical | Public viewer compatibility: fallback allowed. Recording the negotiated group per request needs a header or log field confirmed in AWS documentation (not verified here) | **Documented** (CloudFront, Sept 2025: hybrid PQ key exchange on all viewer security policies). No distribution exists yet |
| 2 | Edge → origin (CloudFront → internal ALB through a VPC origin) | AWS | 1.2 configured (the origin protocol setting lists `TLSv1.2` as its highest); whether 1.3 is negotiated is not documented | **Classical assumed**: no AWS document read here says CloudFront offers ML-KEM to origins | ALB certificate from ACM for `origin_domain`, classical; CloudFront checks it against that name | No public path: the ALB is internal and reachable only through the VPC origin. Its security group admits the CloudFront origin-facing prefix list, then only the VPC-origin group (`docs/CLOUD.md` steps C3–C4) | Designed (`infra/terraform/modules/edge`, `service`); **not measured**; treated as classical until AWS documents otherwise |
| 3 | ALB listener (the far end of hop 2) | AWS; Foldmark (policy) | 1.3 (+1.2 with the `1-2` policy) | `ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09` by default (`alb_ssl_policy` accepts only the two PQ policies; checker rule ALB-1) offers SecP256r1MLKEM768, SecP384r1MLKEM1024 and X25519MLKEM768, with classical fallback; `ELBSecurityPolicy-TLS13-1-3-PQ-2025-09` is TLS 1.3 only. Hops 2 and 3 are one connection, so a hybrid group is used only if CloudFront offers one | ACM, classical | Hybrid offered, classical fallback (ALB has no hybrid-only policy and no custom policies) | **Documented** (ALB/NLB, Nov 2025); configured, not applied. Confirm with `aws elbv2 describe-ssl-policies` in the account |
| 4 | ALB → app task (ECS Fargate, port 8443) | Foldmark | 1.2/1.3 | Classical assumed: the ALB is the client and is not documented to offer ML-KEM to targets. The task would accept a hybrid group if offered and if the image's OpenSSL is 3.5 or later (hop 7) | The task serves a certificate it generates at start (`axiom serve --tls-self-signed`, ECDSA P-256, 30 days). The ALB does not validate target certificates, so the certificate does not authenticate the task; AWS documents that VPC traffic between the load balancer and its targets is authenticated at the packet level | App subnets only; the task's security group admits 8443 from the ALB's group alone | Designed; **not measured** |
| 5 | API ↔ worker (if they ever call each other directly) | Foldmark | 1.3 only | **Hybrid-only** X25519MLKEM768; classical and TLS 1.2 peers refused | Mutual TLS: workload certificates from an internal CA, CRL checked | No fallback: a peer that cannot do hybrid fails closed | **Observed on loopback** (13/13 scenarios). In this build the API and worker share one process; in the AWS design they share the database and an outbox rather than calling each other |
| 6 | API/worker → RDS PostgreSQL | AWS (server); Foldmark (client settings) | 1.3 (set `ssl_min_protocol_version`); `rds.force_ssl=1` | Classical: RDS documents TLS 1.3, not ML-KEM | RDS CA bundle, `sslmode=verify-full` | No plaintext; no TLS below the configured minimum | **Documented** (RDS for PostgreSQL TLS 1.1–1.3). Hybrid unavailable on this hop; compensating controls: private subnet, IAM or Secrets Manager credentials, KMS at rest |
| 7 | API/worker → KMS, Secrets Manager | AWS | 1.3 | X25519MLKEM768 offered by KMS (all endpoints and Regions) and Secrets Manager (all Regions except China) when the client offers it. Python clients need OpenSSL ≥ 3.5 in the container | AWS service certificates, classical | Client offers hybrid first; endpoints accept classical clients | **Documented**. Client side **observed**: this interpreter's OpenSSL 3.5.9 offers X25519MLKEM768 first. The container image must be checked (`python -c "import ssl; print(ssl.OPENSSL_VERSION)"`) |
| 8 | API/worker → S3 | AWS | 1.2/1.3 | Not confirmed by an AWS document found in this run | AWS certificates, classical | Bucket policy denies non-TLS requests | **Not measured** |
| 9 | API → broker or aggregator (e.g. SnapTrade) | Partner | Partner's choice | Partner's choice; Foldmark offers hybrid first and accepts what the partner supports (a partner boundary, disclosed, not forced) | Partner certificate, verified against the system trust store | Classical fallback allowed and recorded per connection | **Not connected** in this build. Measure with `axiom security probe <partner API host>` once access is approved |
| 10 | API → optional language-model provider | Provider | Provider's choice | Python SDK on OpenSSL 3.5 offers hybrid first; server support not measured | Provider certificate | Off by default; private records are not sent by default | **Not measured**; the provider is off unless an operator sets `FOLDMARK_LLM_PROVIDER` |
| 11 | Browser → current Render demo | Render | Render's choice | Not measured | Render-managed certificate | Demo only | **Not measured**: this build container cannot resolve external hosts (its HTTPS goes through an intercepting proxy, so a handshake from here describes the proxy). Run `uv run axiom security probe foldmark-demo.onrender.com` from an ordinary network |
| 12 | CI and operators → AWS APIs | AWS; Foldmark | 1.3 | Hybrid where the endpoint and client support it | AWS certificates; GitHub OIDC federation for CI (no stored keys) | n/a | Design (`docs/CLOUD.md`) |

What the loopback tests prove and do not prove. They show that this interpreter's OpenSSL 3.5.9
negotiates X25519MLKEM768, enforces hybrid-only policies from both the client and the server side,
records an allowed classical fallback, and refuses a wrong hostname, a revoked, expired or
untrusted certificate, a TLS 1.2 downgrade, and a missing or revoked workload certificate. They
say nothing about a deployed endpoint: each provider row above must be measured on the real
service, SKU and Region before it is relied on.

### Measuring a real endpoint

`uv run axiom security probe HOST [--port 443] [--policy viewer|hybrid-only]` connects with the
system trust store and prints the TLS version, cipher and the group in the server's ServerHello.
`--policy hybrid-only` offers only X25519MLKEM768, so a classical-only endpoint fails, which is
the check for a hop designated hybrid-only. Run it from the network path being measured. From
this build container it fails with `Name or service not known`, which is recorded rather than
worked around.

## 3. Security acceptance matrix

`uv run axiom security acceptance` (run by `scripts/verify.sh`). Last run 2026-12-07:
**56/56 rows passed**. Full table with observed values: `docs/evidence/g3/security-acceptance.md`
(JSON alongside).

| Area | Rows | What is exercised |
|---|---|---|
| transport | 13 | Hybrid negotiation (server and client), allowed fallback on a public-viewer policy, forbidden fallback enforced by either side, TLS 1.2 downgrade refused, wrong hostname, revoked, expired and untrusted certificates, internal mTLS accepted, missing and revoked workload certificate refused |
| identity | 4 | A sign-in code used twice; a signed-out session (other sessions unaffected); a session past its expiry; session tokens stored only as SHA-256 digests |
| authorization | 13 | Another user's receipt, decision, proposal approval and draft (each 404, indistinguishable from missing); the owner's own read; a stale order-sheet digest (`SHEET_MISMATCH`), a draft made before the rule changed (`DRAFT_OUTDATED`), a Practice run planned before the clock moved (`RUN_OUTDATED`), an expired proposal; order routing: digest binding, a changed account snapshot, mode and tenant isolation, live trading off by default |
| receipts | 4 | ML-DSA-65 receipt over the original and an altered record; the append-only receipt store and a file-level edit read back as `MISMATCH`; a signed checkpoint detects a deleted ledger tail |
| keys | 9 | Envelope opens only with its own context; tenant B refused; a rewritten stored context refused; a flipped ciphertext bit refused; key-encryption-key rotation (new key opens, old refused, ciphertext unchanged); 1,000 seals with distinct nonces; signing-key rotation through the lineage; a forged rotation and a wrong pinned root refused |
| recovery | 7 | Online backup with an ML-DSA-65 signed manifest; restore reproduces cash, holdings and receipts; a non-empty target, an altered file, an edited manifest, an unknown signing key and an altered ledger (caught by the start-up chain check) are refused |
| incident | 6 | Incident shutdown revokes sessions, stops autoplay and refuses sign-in and commands (503 `INCIDENT_SHUTDOWN`); the background engine idles; the shutdown survives a restart; clearing needs a reason, is logged, and leaves old sessions revoked; the routing kill switch vetoes a queued order |

All rows use SYNTHETIC data, temporary directories and 127.0.0.1. No real credential, endpoint,
order or cloud resource is involved.

## 4. Controls in the code

| Control | Implementation | Test |
|---|---|---|
| Email-code sign-in | 6 digits, 10-minute expiry, 5 attempts, 5 sends per hour, stored as an HMAC verifier; single use | `tests/integration/test_api.py`, matrix |
| Sessions | Random 256-bit bearer token, stored as SHA-256; 7-day lifetime in the demo; sign-out revokes | matrix identity rows |
| Ownership | Every query is scoped to the signed-in user; another user's object reads as missing | `test_api.py`, `test_ask_flows.py`, matrix |
| Consent and approvals | Explicit `confirm`; a rule draft is bound to the rule version it was drafted from; an approval can be bound to the order sheet's SHA-256 digest; proposals expire | matrix authorization rows |
| Language model | Off by default; no tools; cannot write, approve, pause or place orders; private records not sent by default | `tests/unit/test_ask_grounding.py`, `test_ask_flows.py` |
| Ledger | Append-only hash chain, replayed and reconciled at every start-up; a failure halts all writes | `test_e1_*`, matrix recovery rows |
| Receipts | Append-only table (triggers), content-addressed, integrity re-checked on read | matrix receipts rows |
| Signed checkpoints and manifests | ML-DSA-65; key lineage from a pinned root; KMS `ML_DSA_65` signer contract for production | `test_security.py`, matrix |
| Envelope encryption | AES-256-GCM, one data key per record, context as associated data; KMS `GenerateDataKey`/`Decrypt` contract with an encryption context | `test_security.py`, matrix |
| Incident shutdown | `axiom ops incident open|clear|status`; append-only log with actor and reason | `tests/integration/test_security_ops.py`, matrix |
| Backup and restore | `axiom ops keygen|backup|restore|restore-drill` | `test_security_ops.py`, matrix |
| Live trading | No live route in the hosted API; the routing layer's live dispatch sits behind five default-off gates | `axiom routing drill` |

## 5. Not implemented, and who decides

| Gap | Needed before | Owner |
|---|---|---|
| Passkeys or MFA; step-up in the hosted API (the routing layer has step-up for live approval) | Any real account | Engineering; operator decision on the identity provider |
| Secure mobile keystore and refresh tokens (the web client keeps the token in memory) | Native release | Engineering |
| Data export and deletion; retention schedule | Real customer data | Operator with Canadian privacy counsel |
| Log pipeline checked on AWS after the first apply: app logs in CloudWatch, CloudFront and ALB access logs read for cookies, tokens, codes and e-mail addresses (`docs/CLOUD.md` section 4). Done in code: redacting JSON log lines, query-free access lines, no bodies logged, WAF request sampling off. **Fixed in G3b:** the demo-inbox ticket travelled in a query string, which CDN and load balancer access logs keep; it is now a POST body | Cutover A | Operator (read the logs); Engineering |
| Rate limits beyond per-email code limits. Designed but not applied: the production WAF (per-IP rate limit, AWS common and known-bad-inputs rule groups; $8.90 a month in `docs/CLOUD.md`) | Public pilot | Engineering; operator (WAF is billed) |
| Post-quantum certificates for server authentication | When browsers and ACM support them | Industry; revisit yearly |
| KMS-backed signer and key provider exercised against real KMS | Hosted pilot | Operator: AWS account and approved test context |
| Measurements of rows 1–4 and 6–12 on real endpoints | Cutover | Operator: AWS account; partner access for row 9 |

## 6. Key loss and rotation

- **Key-encryption keys (KMS).** Rotation re-wraps data keys without touching ciphertext
  (`rewrap`; KMS `ReEncrypt` in production). A scheduled key deletion has a 7–30 day waiting
  period in KMS; a destroyed key makes its records unreadable. For broker tokens that is
  acceptable: the user reconnects. Nothing else depends on a single key.
- **Signing keys.** A new key is admitted only with a rotation record signed by the current key,
  so verifiers that pin the first key follow the lineage. Old public keys stay in the registry,
  so old checkpoints keep verifying. If the current private key is lost before a rotation, the
  operator pins a new root out of band and records why; earlier records stay verifiable against
  the old public key.
- **Backup signing key.** Generated by `axiom ops keygen` into a directory outside every data
  directory (mode 0600); production uses a KMS `ML_DSA_65` key whose private half never leaves
  KMS.

## Sources checked on 2026-12-07

- CloudFront viewer protocols and post-quantum key exchange: https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/secure-connections-supported-viewer-protocols-ciphers.html ; announcement https://aws.amazon.com/about-aws/whats-new/2025/09/amazon-cloudfront-TLS-policy-post-quantum-support
- ALB security policies (PQ policies): https://docs.aws.amazon.com/elasticloadbalancing/latest/application/describe-ssl-policies.html ; announcement https://aws.amazon.com/about-aws/whats-new/2025/11/network-load-balancers-post-quantum-key-exchange-tls
- KMS hybrid post-quantum TLS: https://docs.aws.amazon.com/kms/latest/developerguide/pqtls.html ; Secrets Manager: https://docs.aws.amazon.com/secretsmanager/latest/userguide/pqtls.html
- KMS ML-DSA keys: https://docs.aws.amazon.com/kms/latest/developerguide/mldsa.html
- RDS for PostgreSQL TLS: https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/PostgreSQL.Concepts.General.SSL.html
- S3 Object Lock: https://docs.aws.amazon.com/AmazonS3/latest/userguide/object-lock-managing.html
- ALB targets (the load balancer does not validate target certificates; VPC traffic between the load balancer and targets is authenticated at the packet level): https://docs.aws.amazon.com/elasticloadbalancing/latest/application/load-balancer-target-groups.html
- CloudFront VPC origins: https://docs.aws.amazon.com/AmazonCloudFront/latest/DeveloperGuide/private-content-vpc-origins.html

These pages were found by web search; their content was not fetched in full from this container.
Re-check each before relying on it, and confirm the policy names in the account.
