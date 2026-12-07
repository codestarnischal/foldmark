| Area | Control | Case | Expected | Observed | Result |
|---|---|---|---|---|---|
| transport | hybrid key establishment with a modern client | hybrid negotiated | handshake succeeds with X25519MLKEM768 | TLSv1.3 X25519MLKEM768 | PASS |
| transport | forbidden fallback, enforced by the server | classical-only client refused by hybrid-only server | handshake refused | refused: [SSL: SSLV3_ALERT_HANDSHAKE_FAILURE] ssl/tls alert handshake failure (_ssl.c:1035) | PASS |
| transport | viewer compatibility policy, modern client | public viewer prefers hybrid | handshake succeeds with X25519MLKEM768 | TLSv1.3 X25519MLKEM768 | PASS |
| transport | allowed fallback (recorded) for an old client | public viewer allows classical fallback | handshake succeeds with X25519 | TLSv1.3 X25519 | PASS |
| transport | forbidden fallback, enforced by the client on an internal link | hybrid-required client refuses classical-only server | handshake refused | refused: [SSL: SSLV3_ALERT_HANDSHAKE_FAILURE] ssl/tls alert handshake failure (_ssl.c:1035) | PASS |
| transport | certificate name check | wrong hostname refused | handshake refused (hostname) | refused: certificate verification failed: Hostname mismatch, certificate is not valid for 'wrong.invalid'. | PASS |
| transport | certificate revocation (CRL) check | revoked certificate refused | handshake refused (revoked) | refused: certificate verification failed: certificate revoked | PASS |
| transport | certificate validity period | expired certificate refused | handshake refused (expired) | refused: certificate verification failed: certificate has expired | PASS |
| transport | trust anchor check | untrusted issuer refused | handshake refused (unable to get local issuer) | refused: certificate verification failed: unable to get local issuer certificate | PASS |
| transport | forbidden downgrade to TLS 1.2 (no hybrid group exists there) | TLS 1.2-only client refused on a hybrid-only link | handshake refused (protocol version) | refused: [SSL: TLSV1_ALERT_PROTOCOL_VERSION] tlsv1 alert protocol version (_ssl.c:1035) | PASS |
| transport | workload authentication on a hybrid-only internal link | internal mTLS: workload certificate accepted | handshake succeeds with X25519MLKEM768, client authenticated as worker.foldmark.internal | TLSv1.3 X25519MLKEM768 | PASS |
| transport | unauthenticated workload refused | internal mTLS: missing workload certificate refused | handshake refused (certificate required) | refused: [SSL: TLSV13_ALERT_CERTIFICATE_REQUIRED] tlsv13 alert certificate required (_ssl.c:2663) | PASS |
| transport | revoked workload credential (CRL) refused by the server | internal mTLS: revoked workload certificate refused | handshake refused (revoked) | refused: [SSL: SSLV3_ALERT_CERTIFICATE_REVOKED] ssl/tls alert certificate revoked (_ssl.c:2663) | PASS |
| identity | one-time code hygiene | the same sign-in code used twice | second use refused (401) | first 200; second 401 INVALID_OR_EXPIRED_CODE | PASS |
| identity | revoked credentials | a signed-out session token | refused (401); other sessions unaffected | revoked 401 UNAUTHENTICATED; other session 200 | PASS |
| identity | session lifetime | a session past its expiry time | refused (401) | 401 UNAUTHENTICATED | PASS |
| identity | secret storage | session token at rest | only a SHA-256 digest is stored | raw token in database files: False; SHA-256 digest rows: 1 | PASS |
| authorization | tenant isolation | read another user's receipt | indistinguishable from missing (404) | 404 NOT_FOUND | PASS |
| authorization | tenant isolation | read another user's decision | indistinguishable from missing (404) | 404 NOT_FOUND | PASS |
| authorization | tenant isolation | approve another user's proposal | indistinguishable from missing (404) | 404 NOT_FOUND | PASS |
| authorization | tenant isolation | consent with another user's draft | indistinguishable from missing (404) | 404 NOT_FOUND | PASS |
| authorization | tenant isolation | owner reads the same receipt | 200, integrity VERIFIED | 200 VERIFIED | PASS |
| authorization | stale authorization | approval bound to a different order-sheet digest | refused (409 SHEET_MISMATCH); proposal still awaiting approval | 409 SHEET_MISMATCH | PASS |
| authorization | stale authorization | consent to a draft made before the rule changed | refused (409 DRAFT_OUTDATED) | 409 DRAFT_OUTDATED | PASS |
| authorization | stale authorization | start a Practice run planned before the clock moved | refused (409 RUN_OUTDATED) | run run-a6c029e1f0e7: 409 RUN_OUTDATED | PASS |
| authorization | stale authorization | approve a proposal after it expired | refused (409 PROPOSAL_NOT_ACTIONABLE, EXPIRED) | 409 PROPOSAL_NOT_ACTIONABLE: proposal is EXPIRED | PASS |
| authorization | stale authorization (order routing) | approval bound to digest | drill scenario passes | changing quantity changed the digest; the old approval matched nothing and could be revoked | PASS |
| authorization | stale authorization (order routing) | snapshot change requires new proposal | drill scenario passes | the account changed after the proposal: vetoed SNAPSHOT_CHANGED | PASS |
| authorization | tenant isolation (order routing) | mode and tenant isolation | drill scenario passes | a Practice book refuses live sheets and live mode; another tenant cannot see or cancel | PASS |
| authorization | live trading off by default | live off by default | drill scenario passes | with no deployment capability (the default) a fully approved live order is vetoed | PASS |
| receipts | altered receipt | stored receipt changed in place | UPDATE refused; a file-level edit reads back as MISMATCH | UPDATE refused by trigger: True; after a direct file edit the read-back says MISMATCH | PASS |
| receipts | receipt signature (ML-DSA-65) | original receipt | verifies | verified; signature 3309 bytes | PASS |
| receipts | altered receipt | one field changed after signing | signature check fails | refused | PASS |
| receipts | audit checkpoint (ML-DSA-65) | newest ledger event deleted | signed checkpoint detects the truncation | checkpoint at seq 12 verified; after deleting the newest event: ledger is missing event 12 covered by checkpoint 0 (truncated or rewritten) | PASS |
| keys | signing key rotation | receipt signed by the rotated key | verifies through the lineage from the pinned root | lineage verified; receipt verified | PASS |
| keys | signing key rotation | rotation record not signed by the current key | lineage refused | refused | PASS |
| keys | signing key rotation | verifier pinned to a different root key | lineage refused | refused | PASS |
| keys | envelope encryption (AES-256-GCM) | open with the record's own context | plaintext returned | opened | PASS |
| keys | tenant/environment boundary | open tenant A's record as tenant B | refused | refused | PASS |
| keys | tenant/environment boundary | stored context rewritten to tenant B | refused (tag check) | refused | PASS |
| keys | envelope encryption (AES-256-GCM) | one ciphertext bit flipped | refused | refused | PASS |
| keys | key-encryption-key rotation | re-wrapped under the new key | opens with the new key, not the old; ciphertext unchanged | new key opens; old key refused | PASS |
| keys | envelope encryption (AES-256-GCM) | 1,000 seals | 1,000 distinct data keys and nonces | 1000 distinct nonces | PASS |
| recovery | backup and restore | signed backup written | 3 databases copied online; manifest signed with ML-DSA-65 | 3 files; ledger head seq 18; signature 3309 bytes | PASS |
| recovery | backup and restore | restore reproduces the account | same cash, holdings and receipts; start-up check passes | ledger hash chain verified, accounts reconciled, forecast hashes verified; total 1999.70 CAD; receipt VERIFIED | PASS |
| recovery | backup and restore | restore refuses a non-empty target | refused | refused: restore target /tmp/foldmark-security-f42od9eg/restore/restored is not empty; restore into a new directory | PASS |
| recovery | backup and restore | altered backup file refused | refused: file hash differs | refused: ledger.sqlite does not match the manifest | PASS |
| recovery | backup and restore | manifest edited to match is refused | refused: signature | refused: manifest signature does not verify | PASS |
| recovery | backup and restore | manifest re-signed by an unknown key is refused | refused: key not in the pinned lineage | refused: manifest signing key refused: unknown signing key mldsa65:f44ed3da86035f3e | PASS |
| recovery | backup and restore | restore of an altered ledger is refused at start-up | refused: hash chain broken; copy removed | refused: restored copy failed the start-up integrity check: integrity check failed: hash chain broken at event 8d0717a9-0772-49bf-8a07-04b4831d3c9e | PASS |
| incident | incident shutdown | operator opens an incident | every session revoked, autoplay stopped, commands and sign-in refused (503) | sessions revoked 4; portfolio 503 INCIDENT_SHUTDOWN; sign-in 503 INCIDENT_SHUTDOWN | PASS |
| incident | incident shutdown | background engine during an incident | does no work | {"incident": true} | PASS |
| incident | incident shutdown | service restarted during the incident | still shut down | health status incident; incident {'open': True, 'since': '2026-12-07T16:38:53.750837+00:00'} | PASS |
| incident | incident shutdown | clear without a reason | refused | refused | PASS |
| incident | incident shutdown | after an explicit, recorded clear | old sessions stay revoked (401); a fresh sign-in works; both events logged | old session 401 UNAUTHENTICATED; new session 200; log OPEN, CLEAR | PASS |
| incident | kill switch at the submit boundary | kill switch blocks all | drill scenario passes | global kill switch vetoed the queued order at dispatch | PASS |
