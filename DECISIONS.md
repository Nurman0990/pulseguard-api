# Architecture Decision Records (ADR)

---

## ADR-001: Use `NUMERIC(18, 2)` and `Decimal` Instead of `float` for Money

- **Status**: Accepted
- **Context**: PulseGuard API processes financial balances and payment amounts, and serializes exact amounts into canonical strings for ECDSA cryptographic signatures.
- **Decision**: All monetary values are stored in PostgreSQL as `NUMERIC(18, 2)` and represented in Python exclusively with `decimal.Decimal`. Using `float` (IEEE 754 binary floating-point) is forbidden.
- **Consequences**:
  - Eliminates binary rounding errors (e.g., `0.1 + 0.2 != 0.3`).
  - Guarantees deterministic string formatting (`1250.00`) when constructing ECDSA canonical payloads between the server and Android client.
  - Slightly more verbose serialization in JSON, handled cleanly by Pydantic v2.

---

## ADR-002: Transactional Outbox Pattern Instead of Direct Kafka Publishing from Routers

- **Status**: Accepted
- **Context**: Creating a payment must both persist the transaction in PostgreSQL and publish a `payments.created` event to Kafka. A dual-write (DB commit followed by direct `producer.send()`) can fail partially if Kafka is unreachable or the process crashes between the two operations.
- **Decision**: Payment creation writes both the `transactions` row and an `outbox_events` row within the same ACID PostgreSQL transaction. A dedicated Outbox Relay worker asynchronously polls `PENDING` outbox rows and publishes them to Kafka.
- **Consequences**:
  - Guarantees **at-least-once** event delivery without distributed two-phase commit (2PC).
  - Keeps HTTP payment endpoints fast and resilient to transient Kafka unavailability.
  - Consumers must be idempotent (using `transaction.id` / `event.id`).

---

## ADR-003: ECDSA P-256 with Single-Use `nonce` for Biometric Confirmation

- **Status**: Accepted
- **Context**: Flagged high-risk transactions require out-of-band cryptographic confirmation from the user's paired Android device (backed by Android Keystore biometric-bound keys).
- **Decision**: Use `SHA256withECDSA` over the NIST P-256 (`secp256r1`) curve, binding each signature to a server-generated, single-use, time-bounded `nonce` and a strict canonical payload (`{tx_id}|{amount}|{currency}|{recipient_id}|{nonce}|{expires_at_iso}`).
- **Consequences**:
  - **Tamper resistance**: Any modification to amount, recipient, or currency invalidates the signature.
  - **Replay protection**: `nonce` is unique, has a short TTL (`expires_at`), and is atomically marked `used_at = now()` on verification so a captured signature cannot be replayed.
  - **Hardware backing**: P-256 is natively supported by Android Keystore TEE/StrongBox without extra dependencies.

---

## ADR-004: Strict `Router -> Service -> Repository` Layering with Domain Exceptions

- **Status**: Accepted
- **Context**: Combining HTTP handling, business rules, and SQL queries in route handlers leads to tight coupling, duplicated logic, and code that cannot be reused by Kafka workers.
- **Decision**: Enforce a strict three-tier boundary:
  1. `api` (routers/schemas) handles HTTP transport and input/output validation.
  2. `services` contains pure business logic, never imports `fastapi`, and communicates errors solely via domain exceptions (`app/core/exceptions.py`).
  3. `repositories` encapsulates async SQLAlchemy queries.
  A global FastAPI exception handler translates domain exceptions into HTTP status codes.
- **Consequences**:
  - Business services can be invoked identically from HTTP routers, Kafka workers, and unit tests.
  - Clear separation of concerns and straightforward unit/integration testing.
