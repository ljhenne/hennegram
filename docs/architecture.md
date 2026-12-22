# Hennegram — Architecture & MVP Decisions

Hennegram is a personal photo-sharing application built with a **Python / FastAPI** backend and a **Flutter** frontend. Guided by [Engineering Philosophy](./philosophy.md), we build **piece by piece** in vertical slices—never scaffolding the entire app at once.

## MVP Scope

- Create an account and log in.
- Upload a photo with an optional caption.
- View a reverse-chronological timeline of photos from connected users (public accounts + one-way follow model for MVP).

### Fast-Follows (Deferred — Not Built Yet)

- User tagging, event tagging, and hash tagging.
- Schema design keeps future join tables clean and avoids premature coupling.
- Timeline queries will use cursor pagination on `(created_at, id)`.

## Environments & Infrastructure

Portable Docker containers keep local development and production aligned without vendor lock-in:

| Concern | Local Dev | Production (GCP) |
| --- | --- | --- |
| Runtime | Docker Compose | Cloud Run (FastAPI) |
| Database | Postgres (Docker Compose) | Cloud SQL Postgres |
| Media Storage (Slice 2+) | Local disk or MinIO | Google Cloud Storage (GCS) |

- **Cloud SQL Postgres:** Monthly cost floor is accepted because Cloud Run's local filesystem is ephemeral and Postgres remains portable across clouds and self-hosting.
- **Media storage (`StorageBackend`):** Introduced in Slice 2 (photo uploads) behind a small `StorageBackend` interface so local disk / MinIO in dev and GCS in prod are cleanly swappable.

### Deploying to Cloud Run

Only the shared Cloud SQL instance (`ljhenne-db` / `ljhenne-shared-pg`) is managed outside this repo (in `ljhenne/infra`). Everything Hennegram-specific is handled by `./scripts/deploy.sh` (see the script for exact CLI flags and overrides):

- **Database:** Ensures the logical `hennegram` database and `hennegram_app` user exist on the shared Cloud SQL instance.
- **Project & IAM:**
  - Enables required GCP APIs in the `hennegram` project.
  - Creates the dedicated `hennegram-runner` runtime service account.
  - Grants cross-project Cloud SQL access on `ljhenne-db` and Secret Manager read access for `DATABASE_URL`.
- **Secrets:** Stores `DATABASE_URL` (Cloud SQL Unix socket connection) in Secret Manager.
- **Runtime:** Builds and deploys the container from the repo root to Cloud Run, running Alembic migrations on startup.

Inspect usage and overrides (non-secret defaults live in `scripts/deploy.env.default`):

```bash
./scripts/deploy.sh --help
```

Deploy (or rotate the database password with `ROTATE_DB_PASS=1`):

```bash
./scripts/deploy.sh
```

## Privacy & Data Handling

Aligned with [Engineering Philosophy](./philosophy.md):

- **Minimal PII:** No email address is collected in the MVP. If email is added later (e.g., for recovery), it is never exposed publicly.
- **EXIF hygiene:** Strip GPS / location EXIF metadata from photos for public presentation.

## Slice 1 — FastAPI Auth (Next Step)

Username + password authentication only, with zero third-party auth lock-in. Identity is separated from credentials to support additional auth methods later.

### Database Tables

- **`users`** (stable, provider-independent internal identity)
  - `id` — UUIDv4 (primary key; immutable, opaque; sole foreign key target for all domain tables)
  - `username` — unique, case-insensitive (`LOWER(username)`); mutable public handle, never a foreign key
  - `display_name`
  - `created_at`
- **`auth_identities`** (linkable auth bindings)
  - `id` — UUID (primary key)
  - `user_id` — FK → `users.id` (`ON DELETE CASCADE`)
  - `provider` — canonical auth source (`local_password` in MVP; future `oidc:<issuer_url>`, `passkey`, etc.)
  - `subject` — immutable provider-scoped identifier (`users.id::text` for `local_password`; immutable `sub` claim for future OIDC)
  - `secret_hash` — Argon2 hash via `pwdlib[argon2]` for `local_password`; `NULL` for federated/passwordless methods
  - `created_at`
  - `last_used_at` — nullable
  - Constraints: `UNIQUE (provider, subject)`; `CHECK ((provider = 'local_password' AND secret_hash IS NOT NULL) OR (provider <> 'local_password' AND secret_hash IS NULL))`
- **`sessions`** (app-local, server-revocable sessions)
  - `id` — UUID (primary key)
  - `user_id` — FK → `users.id` (`ON DELETE CASCADE`)
  - `auth_identity_id` — nullable FK → `auth_identities.id` (`ON DELETE SET NULL`)
  - `token_hash` — unique SHA-256 hash of `secrets.token_urlsafe(32)`
  - `device_label` — optional
  - `created_at`
  - `expires_at`
  - `revoked_at`

### Portable Identity Invariants

- **Single internal anchor:** All domain tables (`sessions`, `photos`, `follows`, future permissions and exports) reference `users.id` exclusively—never `username` or `(provider, subject)`.
- **Single-owner uniqueness:** `UNIQUE (provider, subject)` ensures an external identity maps to at most one `users.id`.
- **No auto-linking on mutable fields:** Linking a new `auth_identities` row to an existing account requires an active authenticated session on that `users.id` (never auto-linked via matching username or unverified email).
- **No-lockout on unlink:** A user cannot unlink or delete their last remaining `auth_identities` row. Unlinking revokes sessions minted by that `auth_identity_id`.
- **App-local sessions:** Sessions are always minted and revoked locally against `users.id`, never proxying external IdP tokens.
- **Explicit non-goal (MVP):** No shared identity platform, OIDC broker, or multi-app federation is built yet; this boundary simply allows future linking/federation without migrating user data, relationships, or permissions.

### Endpoints

- `POST /auth/register`
- `POST /auth/login`
- `POST /auth/logout`
- `GET /me`

### Auth Trade-offs

- **Unified `auth_identities` over split credential/external tables:** Keeps Slice 1 to three tables with no speculative empty table, while enforcing the no-lockout invariant in one place. Method-specific fields (e.g., WebAuthn passkeys) can live in a small side table later if needed.
- **UUIDv4 for `users.id` over UUIDv7:** Avoids leaking account-creation timestamps in public user IDs; timeline pagination already uses `(created_at, id)`.
- **Opaque hashed bearer tokens over JWTs:** Storing `SHA-256(token)` in `sessions` enables instant server-side revocation and avoids JWT security/lifecycle footguns. The Flutter client stores the bearer token in `flutter_secure_storage`.
- **Self-owned recovery:** Owning auth means password recovery is our responsibility later. For the family MVP, an admin CLI reset is acceptable before introducing SMTP.

## Next Session Pickup

Build **Slice 1** step by step with the user driving—starting from project setup, Postgres + migrations, auth models/endpoints, and behavioral tests.
