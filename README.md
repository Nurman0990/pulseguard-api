# PulseGuard API

**PulseGuard API** — event-driven платёжный и антифрод-бэкенд на Python 3.12+/FastAPI с транзакционным Outbox, Apache Kafka (KRaft), AI-вердиктами и аппаратным криптографическим подтверждением подозрительных операций (**ECDSA P-256 / Android Keystore**) для парного мобильного клиента **`pulseguard-android`**.

---

## Архитектура

```mermaid
flowchart LR
    Client["Client / pulseguard-android"] -->|POST /payments + Idempotency-Key| API["FastAPI (Router -> Service -> Repo)"]
    API -->|ACID: SELECT FOR UPDATE + Outbox| PG[("PostgreSQL 16")]
    PG -->|SKIP LOCKED| Outbox["Outbox Publisher Worker"]
    Outbox -->|payments.created| Kafka["Apache Kafka (KRaft)"]
    Kafka --> AF["Antifraud Consumer + AI Verdict"]
    AF -->|Bad / Poison| DLQ["payments.dlq"]
    AF -->|Score >= 50: Challenge + Nonce| PG
    AF -->|security.challenge / payment.completed| Redis[("Redis 7 (ZSET + Pub/Sub)")]
    Redis -->|WS /api/v1/ws/alerts| Client
    Client -->|SHA256withECDSA DER Signature| Confirm["POST /payments/{tx_id}/confirm"]
    Confirm -->|Verify P-256 + Nonce + Settle| PG
```

Подробнее:
- [ARCHITECTURE.md](ARCHITECTURE.md) — слоистая архитектура, схема БД, формат канонической строки ECDSA P-256 и WebSocket-событий.
- [DECISIONS.md](DECISIONS.md) — ADR по ключевым техническим решениям.
- [BENCHMARKS.md](BENCHMARKS.md) — замеры PostgreSQL на 1 000 000 строк (`71.0x` ускорение) и нагрузочный тест Locust.

---

## Ключевые инженерные решения

| Механизм | Реализация |
|---|---|
| **Точность денег** | `Decimal` + PostgreSQL `NUMERIC(18, 2)` с `CHECK (balance >= 0, held_balance >= 0, amount > 0)`. |
| **Идемпотентность платежей** | Заголовок `Idempotency-Key`: Redis lock (`SET NX`) + `UNIQUE` в PostgreSQL (`409 Conflict` при несовпадении payload). |
| **Защита от Race Condition и Deadlock** | `SELECT ... FOR UPDATE` (`populate_existing=True`), блокировка отправителя и получателя строго в порядке возрастания UUID. |
| **Transactional Outbox** | Атомарная запись в `outbox_events` в одной транзакции с платежом + воркер с `FOR UPDATE SKIP LOCKED` и частичным индексом. |
| **Антифрод + DLQ** | Redis ZSET sliding window (`> 3` за 60с), крупная сумма, `> 3x` среднего чека; ручной commit offset; poison-сообщения уходят в `payments.dlq`. |
| **AI-вердикты + Fallback** | Structured JSON через `httpx` (таймаут 5с) + кэш в Redis + детерминированный `fallback` при недоступности LLM. |
| **Криптоподтверждение (Android)** | X.509 PEM на кривой `SECP256R1`, подпись `SHA256withECDSA` (ASN.1 DER), одноразовый `nonce` (TTL 120s, `409` при Replay, `410` при истечении). |
| **SQL-аналитика** | PostgreSQL CTE + оконные функции: `AVG() OVER (ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)`, `LAG()`, `DENSE_RANK()`. |

---

## Быстрый старт

### Вариант 1: Локальная разработка (`uv` + инфраструктура в Docker)

```powershell
Copy-Item .env.example .env
docker compose up -d
uv sync --dev
uv run alembic upgrade head
uv run uvicorn app.main:app --reload
```

В отдельных терминалах запустите воркеры:

```powershell
uv run python -m app.workers.outbox_publisher
uv run python -m app.workers.antifraud_consumer
```

### Вариант 2: Полный стек в Docker Compose

```powershell
docker compose --profile full up -d --build
```

---

## Эндпоинты (`/api/v1` и системные)

- **System**: `GET /health`, `GET /ready`
- **Auth**: `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `POST /api/v1/auth/refresh`, `POST /api/v1/auth/logout`
- **Devices**: `POST /api/v1/devices/enroll`, `GET /api/v1/devices`, `DELETE /api/v1/devices/{device_id}`
- **Wallet & Payments**: `GET /api/v1/wallet/me`, `POST /api/v1/payments`, `GET /api/v1/payments`, `GET /api/v1/payments/{tx_id}`
- **Security & WebSocket**: `GET /api/v1/security/alerts`, `POST /api/v1/payments/{tx_id}/confirm`, `POST /api/v1/payments/{tx_id}/reject`, `WS /api/v1/ws/alerts`
- **Analytics**: `GET /api/v1/analytics/spending-summary?days=30`

---

## Проверки и бенчмарки

```powershell
uv run ruff check app tests scripts
uv run ruff format --check app tests scripts
uv run mypy app tests
uv run pytest -v
uv run python -m scripts.benchmark_sql
uv run locust --headless -u 20 -r 5 -t 15s --host http://127.0.0.1:8000
```
