# CardiCue - privacy & security compliance notes

> Engineering notes, **not legal advice**. No software is "HIPAA/GDPR compliant" by itself: compliance is a property of how an
> organisation runs it. This file lists what the code now does, and what only the clinic / operator can do.
> Which law applies depends on where patients are: **Philippines - Data Privacy Act (RA 10173)** and NPC rules; **EU/UK residents - GDPR**;
> **US patients/payers - HIPAA**. A Data Protection Officer or privacy lawyer should sign off before real patient data goes live.

## Technical controls implemented in the code

| Need | Control | Where |
|---|---|---|
| Access control | Role-based permissions, per-clinic isolation enforced centrally in the ORM (fail closed), proven by tests and a live websocket test | `utils.py`, `tenancy.py`, `tests/live_smoke.py` |
| Unique identity, strong auth | PBKDF2-SHA256 (200k) hashes, 10+ char password policy with common-password block, lockout per user (5 -> 5 min) **and per IP (20 failures / 10 min)** | `states/auth.py`, `utils.py`, `ratelimit.py` |
| Automatic logoff | Server-side idle timeout (clinical 120 min, admin 30 min (`SESSION_IDLE_MINUTES_CLINICAL` / `_ADMIN`, or `SESSION_IDLE_MINUTES` for all; invalid or 0 values fall back to the default, never "off"), absolute session 8 h; verified live | `tenant_middleware.py` |
| Audit controls | Every create/update/delete/sign-in/PDF download **and every patient-chart view / data export / erasure** is logged | `states/crud.py`, `states/context.py`, `privacy.py` |
| Audit integrity | Per-clinic SHA-256 hash chain, rows immutable in-app, `python -m scripts.verify_audit` (`--anchor` prints the head hash to store off-server) | `audit_integrity.py` |
| Transmission security | TLS at the proxy (`deploy/nginx.conf`: HSTS, CSP, no-sniff, frame/referrer policies); API sends `Cache-Control: no-store` | `deploy/nginx.conf`, `api.py` |
| Rate limiting / abuse | API per-IP and per-token limits (429 + Retry-After), edge limits in nginx | `ratelimit.py`, `api.py` |
| Backups & recovery | Encrypted (AES, scrypt key), verified, retention, optional S3, tested restore | `scripts/backup.py`, `scripts/restore.py` |
| Data-subject access / portability | One-file JSON export of a patient and all linked records | `privacy.py`, `scripts/dsar.py export` |
| Erasure / minimisation | Irreversible de-identification of identifiers, clinical+billing rows kept de-identified | `privacy.py`, `scripts/dsar.py anonymize` |
| Logging without PHI | Structured logs carry clinic id + codes only; scrubber masks emails/phones/tokens; Sentry gets no bodies, cookies, locals or user data | `observability.py` |

## Things only you (the operator) can do - required before go-live

1. **Appoint a DPO / privacy officer** and, in the Philippines, **register with the NPC** if you meet the thresholds; keep a Privacy Impact Assessment.
2. **Lawful basis + privacy notice + consent forms** for patients (treatment, billing, insurance verification, any LLM/third-party processing).
3. **Contracts:** HIPAA Business Associate Agreements / GDPR Data Processing Agreements with every processor that can see PHI - hosting, backup storage (S3), Sentry (**off by default; leave `SENTRY_DSN` unset, or sign a DPA first**), any LLM provider used by `llm.py`.
4. **Encryption at rest:** use an encrypted volume / managed PostgreSQL with encryption at rest. The app encrypts *backups*, not the live database. Keep `BACKUP_KEY` in a secret manager, never in git.
5. **Secrets & hardening:** change the seeded `admin / admin123` account **before** first real use; set `FORCE_HTTPS=1`, `TRUST_PROXY=1` behind your proxy; restrict DB network access; patch the OS and images.
6. **Retention schedule:** decide how long medical/billing records must be kept (law + insurer rules) and when to de-identify (`scripts/dsar.py`); document it.
7. **Breach response plan:** notification deadlines are short (GDPR 72 h to the regulator; PH NPC 72 h; HIPAA up to 60 days). Rehearse it. Logs + audit chain exist to support the investigation.
8. **Workforce training and access reviews** (quarterly): remove leavers, check roles, run `scripts.verify_audit`.
9. **Restore drills:** restore the latest backup to a scratch database at least quarterly.
10. **Independent penetration test** before opening to the public internet.

## Known limits (honest list)

* Audit hash chain detects edits/deletes in the middle of the log; deleting the **newest** rows or a full re-computation by someone with raw DB access is only detectable if you keep an off-server anchor (`--anchor`).
* Rate limiting is in-process (single instance). Behind several instances use the nginx limits too.
* Sessions live in the database; the browser keeps the token in local storage (Reflex default).
* No field-level encryption of individual columns; no automatic data-retention job; erasure/export are operator scripts, not a self-service patient portal.
* Idle timeout is event-based: a page left open will be logged out on the next click, not by a visible countdown.
