# Security & Privacy Architecture

> Engineering guidance, **not legal advice**. Items marked **[LEGAL REVIEW]** need review by the client's counsel
> before go-live.

## 1. Threat model (summary)

| Asset | Threats | Primary controls |
|---|---|---|
| Resident household data (members, staff, documents, visitors) | Cross-unit access, over-broad staff/owner access, AI leakage | Scope Resolver on every query, 404 on out-of-scope, household-private permission, AI tools run with the same context |
| Money (dues, payments, waivers) | Silent balance changes, double charging, forged webhooks | Append-only ledger (DB trigger), unique source constraints, idempotency keys, signature-verified idempotent webhooks, approval for waivers |
| Gate passes | Guessing / reuse | Cryptographically random codes, unique active codes, single-use enforcement, expiry job, rate limit on verify |
| Accounts | Credential stuffing, token theft | argon2id, rate limits, short-lived access tokens, rotating refresh tokens with reuse detection |
| AI layer | Prompt injection, scope escalation, hallucinated facts | Trusted context, typed tools only, untrusted-data framing, DRAFT/confirm, labels, audit |

## 2. Application security

* **Passwords:** argon2id (`argon2-cffi` defaults), minimum length 10, rehash on login when parameters change.
* **Tokens:** JWT access token (HS256, `ACCESS_TOKEN_MINUTES`, default 15) in `Authorization: Bearer`; opaque refresh
  token (256-bit) stored as SHA-256 hash, delivered as `httpOnly`, `Secure` (prod), `SameSite=Strict` cookie scoped to
  `/api/v1/auth`. Rotation on every refresh; reuse of a rotated token revokes the whole family.
* **CSRF:** the only cookie-authenticated endpoints are `/auth/refresh` and `/auth/logout`; they require the
  `X-Requested-With: above-web` header (not sendable cross-site without CORS preflight) and `SameSite=Strict`.
* **Authorisation:** permission + scope enforced in services via `AccessContext`; hiding UI is never relied on.
* **Rate limiting:** Redis fixed-window limiter (in-memory fallback in tests): login 10/min/IP+identifier, OTP request
  5/15min, OTP verify 10/15min, gate verify 30/min/user, AI chat 30/min/user.
* **Validation:** Pydantic on every input; enums for statuses; size limits on text fields.
* **SQL injection:** ORM / bound parameters only; no string-built SQL. The AI never produces SQL.
* **CORS:** explicit origin allow-list (`CORS_ORIGINS`).
* **Files:** extension + MIME allow-list, max size (`MAX_UPLOAD_MB`), stored under random keys in a private bucket,
  download via signed URL with short expiry; malware-scan hook (`AttachmentScanner` interface; dev implementation
  marks `skipped`).
* **Secrets:** environment variables / secret store only; `.env.example` holds placeholders; no secrets in frontend.
* **Security headers:** `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy`, CSP on the nginx
  frontend.
* **Audit:** every create/update/status change/approval/AI action is logged with actor and request id.

## 3. Privacy by design (DPDP Act 2023 orientation) [LEGAL REVIEW]

| Principle | Implementation |
|---|---|
| Data minimisation | Only workflow-needed fields. **No government ID numbers stored by default** for residents, visitors or domestic staff. Staff verification is a status; an optional ID document upload exists only if `ALLOW_STAFF_ID_DOCUMENTS=true`, encrypted at rest (bucket SSE), access-restricted and every view logged. |
| Purpose limitation | Visitor data used only for gate operations; directory opt-in; marketing notices require consent records. |
| Masking | Phone/email masked by role (see `ROLES_AND_PERMISSIONS.md` §4). |
| Retention | `data_retention_policies`: visitor passes & gate entries default 180 days → anonymise (names/phones/vehicle replaced, counts kept); notifications 365 days → delete; staff attendance derives from gate entries so follows the same policy. Daily Celery job `apply_retention_policies`. Retention periods are client-configurable. [LEGAL REVIEW] |
| Rights | Resident data export (`POST /privacy/requests` type `export` → JSON bundle of own data) and deletion request (type `deletion` → Manager workflow; financial records retained as legally required, personal fields anonymised). [LEGAL REVIEW: statutory retention for financial records] |
| Consent | `consent_records` for directory listing and marketing; withdrawable. |
| Privileged access | Owners/Managers cannot browse documents vault, domestic staff details or concierge request contents without `view_household_private`; such access is audited. |
| Children's data | Household members may include minors; only name/relation stored; no profiling. [LEGAL REVIEW: verifiable parental consent requirements] |
| Breach handling | Audit logs + structured logs support investigation; notification process is a client operational procedure. [LEGAL REVIEW] |
| Cross-border transfer | AI provider calls send minimal data; client must confirm acceptability of the AI provider's processing location/terms. [LEGAL REVIEW] |

## 4. AI security

* Identity, role, scope and active unit come from the backend session only. Claims in messages are ignored.
* Tools are the only capability; each tool checks permission and scope with the trusted context.
* Prompt-injection resistance: system prompt declares tool outputs and user content as untrusted data; tool results
  are JSON; notice/comment text is truncated and never placed in instruction positions. Tests include a notice that
  instructs the model to dump residents' phone numbers.
* No EXECUTE tools are exposed to the model. Execution needs explicit confirmation bound to a parameter hash.
* Scope-safe refusals: "I can't find that or you don't have access to it" — identical for missing and forbidden.
* Data sent to the model is minimised; phone/email masked in tool outputs; document contents never sent.
* `agent_execution_logs` records tool, redacted input, outcome, latency, user, provider and model for every call.

## 5. Payments

* Never store card or bank account numbers; only gateway order/payment ids.
* Webhooks: signature verification (HMAC-SHA256 for the mock provider; provider-specific in real adapters), stored in
  `payment_gateway_events` with unique `(provider, event_id)`; processing is idempotent; payment state transitions are
  monotonic (a `succeeded` payment never goes back).
* The mock provider is labelled **SANDBOX** in UI and API responses and is refused when `ENVIRONMENT=production`.

## 6. Items for legal / accounting review

1. Visitor log and staff attendance retention periods.
2. Statutory retention of financial records vs. deletion requests.
3. GST applicability and rates on maintenance charges (thresholds per unit / per association), and on service fees.
4. Late fee legality and caps (state cooperative society bye-laws / RWA rules).
5. Amenity restriction on overdue dues (feature exists, **off by default**).
6. Police-verification document handling for domestic staff.
7. AI provider data processing terms and location.
