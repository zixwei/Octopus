# P1 #szsi4m design-clause map (entry gate, posted before code)

Design: cloud-slimming conforming v2-v2.5, P1 sections. This PR is the
scoped slice: security-headers middleware (fail-closed) + CSP report
endpoint + SSRF outbound guard module + backup manifest/verify.
Deferred wiring is listed at the end, not silently claimed.

| Clause | Landing | Test pin | Mutation |
|---|---|---|---|
| Core headers nosniff/no-referrer/frame-ancestors 'none'/base-uri 'none' cannot be ordinarily disabled; switch only toggles CSP mode; config parse failure defaults on; cover 2xx/3xx/4xx/5xx/static/API errors; Permissions-Policy exact `camera=(), microphone=(), geolocation=(), payment=(), usb=()`; form-action 'self' | `app/security_headers.py` ASGI middleware, outermost user middleware in `app/main.py` | header asserts on 200/3xx/401/404/500/static-file/API-error; switch off keeps core four; bad config value still on | delete middleware / allow core-off -> red |
| Middleware fail-closed: internal error rejects response, never naked | middleware catches pre-start downstream/header errors, returns 500 with headers; post-start errors re-raise (cannot rewrite started stream) | exploding route 500 + headers; injected header-builder failure 500 + core headers | swallow-and-pass-through -> red |
| CSP Report-Only first; enforce only after 7d preprod+prod zero violations (wuse判定) | env `OCTOPUS_CSP_MODE` report-only (default) / enforce; invalid value -> report-only | default has Report-Only header and no enforcing header; enforce flips header name only | default enforce -> red |
| CSP report endpoint: body <=16KB, field whitelist {document-uri (origin+path), violated-directive, effective-directive, disposition, status-code}, rate limit IP 60/min tenant 300/min, aggregate/drop counters, sanitized (no PII/token), observation only, never triggers actions | `POST /csp-report` in `app/security_headers.py` router + in-process counters | legal report accepted aggregate+1 (legacy csp-report and Reporting-API array shapes); >16KB 413+drop count; non-whitelist/token fields dropped; 61st/min from one IP 429+drop count | store raw body / drop counters -> red |
| SSRF unified guard: scheme {https,smtp,smtps}+http allowlist-only; ports https443/http80/smtp+smtps{465,587}; reject userinfo; IDN/punycode normalize; IP normalize incl IPv6/ULA/IPv4-mapped/octal/hex forms | `app/ssrf_guard.py` `validate_outbound_url` (single entry) | each bad scheme/port/userinfo/obfuscated-IP form rejected; legal https/smtp587/smtps465/allowlist-http80 accepted | remove a check -> its pin red |
| DNS any-result private/reserved/loopback/link-local/metadata/unspecified/CGNAT/multicast reject; metadata/link-local never allowlistable; connect to validated IP keeping SNI/cert; redirect revalidate each hop | `resolve_and_validate` (injectable resolver), `ValidatedTarget` pins IP+host for SNI, `validate_redirect_chain` | mixed public+private answer rejected; metadata allowlist still rejected; redirect to private rejected; pinned IP is the validated one | check first result only / skip redirect check -> red |
| Allowlist binds tenant+purpose+scheme+host+port, expiry <=90d, audit on add/modify; tenant admin cannot add private, system admin may add public, metadata/link-local refused for everyone | `AllowlistEntry` + `add_allowlist_entry` (role check, audit callback) | expired/wrong-tenant/wrong-purpose rejected; tenant-admin private 403-equivalent + audit; system-admin public add succeeds + audit + then usable; delete-audit mutation red | drop expiry/role/audit -> red |
| Consistent backup: SQLite backup API, manifest {tables, counts, schema_version, created_at, sha256, integrity, fk, audit_verify} all pass or backup fails; retention 14d | `app/backup.py` `create_backup`/`verify_backup` | backup->temp restore: manifest fields, counts match source, integrity/FK/audit pass, sample row readable; tampered file/count fails verify | skip a verify leg -> red |
| Half-consistent backup detected and refused; expired backup restore refused; day-15 backup+manifest auto-deleted with delete-audit, unexpired not deleted | `verify_backup` + `restore_to_temp` + `prune_expired_backups` | truncated/tampered backup refused; expired restore refused; prune deletes only expired and audits each | drop expiry/delete-audit -> red |
| Restore non-resurrection G1: replay tombstones after snapshot point, bump session epoch (pre-restore sessions 401), report diffs, temp DB destroyed after verify | `restore_to_temp(..., tombstone_replay=, epoch_bump=)` hooks; ledger itself is G1/other cards | hooks invoked in order replay->epoch; temp file gone after success and after failure | skip replay hook -> red |

## Deferred (not claimed in this slice)
- Migrating every existing outbound call site (webhook/SMTP/connector/fetch)
  onto the guard + architecture call-site inventory pin.
- Allowlist persistence table + admin HTTP endpoint (guard API + role/audit
  semantics land here; storage/route wiring next slice).
- Backup scheduling, encryption-at-rest/access-control of backup files,
  CSP 7-day observation clock and enforce flip (operational, wuse判定).
- G1 tombstone ledger implementation (hooks only here).

## FAIL fix head (wuse review on 39110e4, mapping comment before push)
- Implementation landed in 17a999c; its CI test failure (2 pre-existing
  tests DID NOT RAISE) root-caused to the headers middleware swallowing
  downstream exceptions inside ServerErrorMiddleware. Fix:
  install_security_headers wraps the whole built stack (outermost),
  exceptions propagate after the headered 500.
- New pins: tests/test_p1_fail_fix_pins.py (delivery/response-complete
  legal pins, isolated mutation-sensitivity tests for B-TEST-1/2,
  CSP degraded-shape matrix, DNS per-class, backup per-leg, restore
  diff report + epoch effect, post-start invariant).
- Scope split (B-SCOPE-1), this PR is slice1 only and does not claim
  P1 completion: outbound call-site migration + inventory pin card
  #fxtzvh; allowlist persistence + admin endpoint card #kmbhva;
  backup encryption at-rest + scheduling card #c44bys (0600 access
  control landed in slice1).

## B-AUDIT-FAILOPEN fix head (wuse list 7909667525, mapping before push)
- Audit-before-effect ordering in both modules: allowlist add/modify
  audits before mutating entries (audit raises -> entries unchanged,
  snapshot restore undoes reentrant callback mutation, error
  surfaces); prune audits before unlink (audit raises -> backup kept,
  reported skipped+audit_failed, remaining expired still processed;
  unlink failure reported prune_failed, never claimed deleted);
  refusal audit best-effort (ordinary audit failure swallowed,
  SSRFRejected with reason always raised, BaseException propagates).
- Pins: tests/test_p1_fail_fix_pins.py B-AUDIT-FAILOPEN section
  (add/modify/reentrant/refusal x2/BaseException/prune partial/
  prune all-fail/unlink failure); literal ordering mutations
  self-run red; existing delete-audit-write mutation pins kept.
