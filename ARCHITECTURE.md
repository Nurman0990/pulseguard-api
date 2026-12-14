# PulseGuard API — Architecture Specification

> **Single Source of Truth** for all implementation stages of PulseGuard API — an event-driven payment and anti-fraud backend with AI risk verdicts and ECDSA biometric confirmation for a paired Android client.

---

## 1. Tech Stack

- **Language & Runtime**: Python 3.12+, `uv` (`pyproject.toml`)
- **Web Framework**: FastAPI + Pydantic v2 (`pydantic-settings`)
- **Database**: PostgreSQL 16 + async SQLAlchemy 2.0 (`asyncpg`) + async Alembic
- **Cache / Ephemeral State**: Redis 7 (`redis.asyncio`)
- **Message Broker**: Apache Kafka (KRaft mode, no Zookeeper)
- **Observability**: `structlog` (JSON structured logs)
- **Quality & Testing**: `ruff`, `mypy` (strict), `pytest`, `pytest-asyncio`, `httpx`

---

## 2. Layered Architecture & Dependency Rules

```
+-------------------------------------------------------------------+
|                         API Layer (app/api)                       |
|   FastAPI Routers, Pydantic Schemas, Dependency Injection,        |
|   Global Domain Exception -> HTTP Response Mapping                |
+---------------------------------+---------------------------------+
                                  | calls
                                  v
+-------------------------------------------------------------------+
|                     Service Layer (app/services)                  |
|   Pure Business Logic, Orchestration, Transaction Boundaries,     |
|   Raises Domain Exceptions (app/core/exceptions.py)               |
+---------------------------------+---------------------------------+
                                  | calls
                                  v
+-------------------------------------------------------------------+
|                  Repository Layer (app/repositories)              |
|   Async SQLAlchemy 2.0 Queries, Persistence, Row Locking          |
+---------------------------------+---------------------------------+
                                  |
                                  v
+-------------------------------------------------------------------+
|              PostgreSQL 16 (Data + Outbox) / Redis 7              |
+-------------------------------------------------------------------+
                                  ^
                                  | polls / consumes
+-------------------------------------------------------------------+
|                    Workers Layer (app/workers)                    |
|   Outbox Relay -> Kafka Producer, Fraud/AI Kafka Consumers, DLQ   |
+-------------------------------------------------------------------+
```

### Strict Architectural Rules

1. **`app/api/`**:
   - Handles HTTP routing, request/response validation (Pydantic v2), and dependency wiring.
   - **Forbidden**: raw SQL queries, SQLAlchemy `select()` statements, and business rules.
2. **`app/services/`**:
   - Encapsulates all domain and business logic.
   - **Forbidden**: importing `fastapi` or raising `HTTPException`. Services only raise custom domain exceptions defined in `app/core/exceptions.py`.
3. **`app/repositories/`**:
   - Encapsulates database reads/writes via async SQLAlchemy `AsyncSession`.
   - **Forbidden**: business decisions, HTTP concepts, or Kafka publishing.
4. **`app/workers/`**:
   - Asynchronous background workers: Transactional Outbox relay and Kafka consumers (anti-fraud scoring, AI verdict enrichment, DLQ handling).
5. **Monetary Precision**:
   - All monetary values **must** use `decimal.Decimal` in Python and `NUMERIC(18, 2)` in PostgreSQL. `float` is strictly prohibited for balances and amounts.

### Project Directory Layout

```text
pulseguard-api/
├── alembic/                  # Async Alembic migrations
│   ├── versions/
│   ├── env.py
│   └── script.py.mako
├── app/
│   ├── api/
│   │   ├── deps.py           # FastAPI dependencies (DB session, Redis, auth)
│   │   └── v1/
│   │       ├── router.py     # v1 API router aggregator
│   │       └── health.py     # GET /health, GET /ready
│   ├── core/
│   │   ├── config.py         # Pydantic BaseSettings
│   │   ├── database.py       # AsyncEngine & async_sessionmaker
│   │   ├── exceptions.py     # Domain exceptions & global HTTP handler
│   │   ├── logging.py        # structlog JSON configuration
│   │   └── redis.py          # Async Redis client & lifecycle
│   ├── models/               # SQLAlchemy 2.0 ORM models (Stage 2+)
│   ├── repositories/         # DB access layer (Stage 2+)
│   ├── schemas/              # Pydantic v2 DTOs (Stage 2+)
│   ├── services/             # Business logic layer (Stage 2+)
│   ├── workers/              # Outbox relay & Kafka consumers (Stage 3+)
│   └── main.py               # FastAPI app factory & lifespan
├── tests/
│   └── test_health.py
├── .github/workflows/ci.yml
├── alembic.ini
├── docker-compose.yml
├── Makefile
├── pyproject.toml
├── ARCHITECTURE.md
└── DECISIONS.md
```

---

## 3. PostgreSQL Database Schema

### 3.1 `users`
| Column | Type | Constraints | Description |
|---|---|---|---|
| `id` | `UUID` | `PK` | User identifier |
| `email` | `VARCHAR(255)` | `UNIQUE NOT NULL` | User login email |
| `password_hash` | `VARCHAR(255)` | `NOT NULL` | Argon2 password hash |
| `balance` | `NUMERIC(18, 2)` | `NOT NULL DEFAULT 0.00 CHECK (balance >= 0)` | Available account balance |
| `held_balance` | `NUMERIC(18, 2)` | `NOT NULL DEFAULT 0.00 CHECK (held_balance >= 0)` | Funds reserved during anti-fraud review |
| `currency` | `CHAR(3)` | `NOT NULL DEFAULT 'KZT'` | ISO 4217 currency code |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Creation timestamp |

### 3.2 `user_devices`
| Column | Type | Constraints | Description |
|---|---|---|---|
| `id` | `UUID` | `PK` | Internal device record ID |
| `user_id` | `UUID` | `FK -> users(id) NOT NULL` | Device owner |
| `device_id` | `VARCHAR(255)` | `UNIQUE NOT NULL` | Client hardware/installation ID |
| `public_key_pem` | `TEXT` | `NOT NULL` | ECDSA P-256 public key in PEM format |
| `is_active` | `BOOLEAN` | `NOT NULL DEFAULT true` | Whether device can sign challenges |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Registration timestamp |
| `revoked_at` | `TIMESTAMPTZ` | `NULL` | Revocation timestamp if deactivated |

### 3.3 `transactions`
Enum `transaction_status`: `PENDING_REVIEW`, `AWAITING_BIOMETRIC`, `COMPLETED`, `REJECTED`, `FAILED`.

| Column | Type | Constraints | Description |
|---|---|---|---|
| `id` | `UUID` | `PK` | Transaction ID |
| `idempotency_key` | `VARCHAR(255)` | `UNIQUE NOT NULL` | Client-supplied idempotency key |
| `sender_id` | `UUID` | `FK -> users(id) NOT NULL` | Payer user ID |
| `recipient_id` | `UUID` | `FK -> users(id) NOT NULL` | Payee user ID |
| `amount` | `NUMERIC(18, 2)` | `NOT NULL` | Transfer amount (`> 0`) |
| `currency` | `CHAR(3)` | `NOT NULL` | ISO 4217 currency code |
| `status` | `transaction_status` | `NOT NULL` | Current lifecycle state |
| `risk_score` | `INTEGER` | `NULL` | Computed fraud score (`0..100`) |
| `ai_verdict` | `JSONB` | `NULL` | Structured AI explanation & verdict |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Creation timestamp |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Last update timestamp |

### 3.4 `security_challenges`
| Column | Type | Constraints | Description |
|---|---|---|---|
| `id` | `UUID` | `PK` | Challenge ID |
| `transaction_id` | `UUID` | `FK -> transactions(id) NOT NULL` | Associated flagged transaction |
| `device_id` | `UUID` | `FK -> user_devices(id) NOT NULL` | Target signing device |
| `nonce` | `VARCHAR(128)` | `UNIQUE NOT NULL` | Single-use cryptographic nonce |
| `canonical_payload` | `TEXT` | `NOT NULL` | Exact canonical string signed by client |
| `expires_at` | `TIMESTAMPTZ` | `NOT NULL` | Challenge expiration time (UTC) |
| `used_at` | `TIMESTAMPTZ` | `NULL` | Timestamp when consumed (replay guard) |

### 3.5 `outbox_events`
Enum `outbox_status`: `PENDING`, `PUBLISHED`, `FAILED`.

| Column | Type | Constraints | Description |
|---|---|---|---|
| `id` | `UUID` | `PK` | Event ID |
| `aggregate_id` | `UUID` | `NOT NULL` | Target entity ID (e.g., `transaction.id`) |
| `event_type` | `VARCHAR(128)` | `NOT NULL` | Domain event name |
| `payload` | `JSONB` | `NOT NULL` | Serialized event payload |
| `status` | `outbox_status` | `NOT NULL DEFAULT 'PENDING'` | Relay delivery status |
| `retry_count` | `INTEGER` | `NOT NULL DEFAULT 0` | Number of publish attempts |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Enqueue timestamp |
| `published_at` | `TIMESTAMPTZ` | `NULL` | Successful publish timestamp |

---

## 4. ECDSA Canonical Payload Specification (Android <-> Server)

For transactions in `AWAITING_BIOMETRIC` status, the paired Android client signs a challenge using **Android Keystore ECDSA (`SHA256withECDSA`, curve P-256 / `secp256r1`)** over the exact UTF-8 bytes of the following canonical string:

```text
{tx_id}|{amount}|{currency}|{recipient_id}|{nonce}|{expires_at_iso}
```

### Field Formatting Rules
1. **`tx_id`**: Lowercase canonical UUIDv4 string (e.g., `550e8400-e29b-41d4-a716-446655440000`).
2. **`amount`**: Fixed-point decimal string with exactly 2 decimal places, no thousands separator (e.g., `1250.00`).
3. **`currency`**: Uppercase 3-letter ISO 4217 code (e.g., `USD`).
4. **`recipient_id`**: Lowercase canonical UUIDv4 string.
5. **`nonce`**: Cryptographically random URL-safe token (min 32 bytes entropy).
6. **`expires_at_iso`**: UTC ISO-8601 timestamp with `Z` suffix and seconds precision (e.g., `2026-12-15T12:05:00Z`).

The server persists the exact generated string in `security_challenges.canonical_payload` and verifies the ASN.1 DER signature against `user_devices.public_key_pem` using that exact stored string.

---

## 5. Planned API Endpoints & Kafka Topics

### API Endpoints (`/api/v1`)
- **System (Stage 1)**:
  - `GET /health` — Liveness probe (process alive)
  - `GET /ready` — Readiness probe (`SELECT 1` on PostgreSQL + `PING` on Redis)
- **Auth & Devices (Stage 2+)**:
  - `POST /api/v1/auth/register` — Register user (sandbox initial balance `100000.00 KZT`)
  - `POST /api/v1/auth/login` — Issue JWT access (15m) & refresh (7d) tokens
  - `POST /api/v1/auth/refresh` — Rotate refresh token via Redis JTI tracking
  - `POST /api/v1/auth/logout` — Revoke refresh token in Redis
  - `POST /api/v1/devices/enroll` — Bind/re-bind Android ECDSA P-256 public key
  - `GET /api/v1/devices` — List user devices
  - `DELETE /api/v1/devices/{device_id}` — Revoke a paired device
- **Wallet & Payments (Stage 2+)**:
  - `GET /api/v1/wallet/me` — Get authenticated user's wallet balances
  - `POST /api/v1/payments` — Create payment (idempotent, `SELECT ... FOR UPDATE`, writes `transactions` + `outbox_events` atomically)
  - `GET /api/v1/payments` — List user transactions with status filter and pagination (`limit`, `offset`, `total`)
  - `GET /api/v1/payments/{tx_id}` — Get payment status & AI verdict
  - `GET /api/v1/security/alerts` — List active, unexpired, unused biometric challenges for the user
  - `POST /api/v1/payments/{tx_id}/confirm` — Submit Base64 ASN.1 DER ECDSA P-256 signature to confirm `AWAITING_BIOMETRIC` transaction
  - `POST /api/v1/payments/{tx_id}/reject` — Reject `AWAITING_BIOMETRIC` transaction and release held funds
  - `WS /api/v1/ws/alerts` — Real-time alert stream (JWT via `Authorization: Bearer` or `?token=...`, backed by Redis Pub/Sub `user:{user_id}:alerts`)

### WebSocket Event Payloads (`user:{user_id}:alerts`)
- **`security.challenge`**:
  ```json
  {
    "type": "security.challenge",
    "tx_id": "<uuid>",
    "amount": "60000.00",
    "currency": "KZT",
    "recipient_id": "<uuid>",
    "risk_score": 85,
    "ai_verdict": { "risk_level": "CRITICAL", "summary": "...", "triggered_rules": ["..."], "recommendation": "...", "source": "fallback" },
    "device_id": "pixel-9-pro",
    "nonce": "<urlsafe-token>",
    "canonical_payload": "<tx_id>|<amount>|<currency>|<recipient_id>|<nonce>|<expires_at_utc_z>",
    "expires_at": "2026-12-15T12:05:00Z"
  }
  ```
- **`payment.completed`**:
  ```json
  { "type": "payment.completed", "tx_id": "<uuid>", "amount": "5000.00", "currency": "KZT", "recipient_id": "<uuid>", "risk_score": 0 }
  ```
- **`payment.rejected`**:
  ```json
  { "type": "payment.rejected", "tx_id": "<uuid>", "amount": "60000.00", "currency": "KZT", "recipient_id": "<uuid>", "risk_score": 50, "ai_verdict": {} }
  ```

### Kafka Topics (Stage 3+)
- **`payments.created`**: Emitted by Outbox Relay when a new payment enters `PENDING_REVIEW`. Consumed by the Anti-Fraud & AI Risk Scoring worker.
- **`payments.flagged`**: Emitted when risk scoring flags a transaction for biometric confirmation (`AWAITING_BIOMETRIC`).
- **`payments.confirmed`**: Emitted when a flagged transaction is confirmed via ECDSA P-256 signature.
- **`payments.dlq`**: Dead-letter queue for malformed or unrecoverable events.
