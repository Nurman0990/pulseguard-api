# PulseGuard API — Performance Benchmarks

All measurements below were executed locally against PostgreSQL 16, Redis 7, and single-process Uvicorn (`Python 3.13`).

---

## 1. PostgreSQL 1,000,000-Row SQL Analytics Benchmark

- **Script**: [`scripts/benchmark_sql.py`](scripts/benchmark_sql.py)
- **Dataset**: `1,000,000` synthetic rows generated in an isolated `bench.transactions` table via `generate_series(1, 1000000)` in **3.00s**.
- **Query**: 30-day CTE daily aggregation + `AVG(...) OVER (ROWS BETWEEN 6 PRECEDING AND CURRENT ROW)` + `LAG(...) OVER (ORDER BY day)` filtered by `(sender_id, status = 'COMPLETED', created_at >= NOW() - INTERVAL '30 days')`.

### Summary Comparison

| Metric | Without Composite Index | With `(sender_id, status, created_at DESC)` | Improvement |
|---|---|---|---|
| **Plan Node** | `Parallel Seq Scan` | `Bitmap Index Scan` + `Bitmap Heap Scan` | Index-backed |
| **Buffers Read/Hit** | `16,484` pages (`hit=16223 read=261`) | `72` pages (`hit=68 read=4`) | **228.9x fewer pages** |
| **Planning Time** | `0.978 ms` | `0.346 ms` | **2.8x faster** |
| **Execution Time** | **`29.308 ms`** | **`0.413 ms`** | **`71.0x` speedup** |

### Raw `EXPLAIN (ANALYZE, BUFFERS)` — Without Index

```text
WindowAgg  (cost=26745.62..26754.66 rows=53 width=104) (actual time=25.523..28.877 rows=28 loops=1)
  Buffers: shared hit=16223 read=261 written=96
  ->  WindowAgg  (cost=26745.62..26753.60 rows=53 width=72) (actual time=25.456..28.788 rows=28 loops=1)
        Buffers: shared hit=16223 read=261 written=96
        ->  Finalize GroupAggregate  (cost=26745.62..26752.81 rows=53 width=40) (actual time=25.421..28.700 rows=28 loops=1)
              Group Key: (date((transactions.created_at AT TIME ZONE 'UTC'::text)))
              ->  Gather Merge  (cost=26745.62..26751.31 rows=44 width=44) (actual time=25.413..28.665 rows=51 loops=1)
                    Workers Planned: 2
                    Workers Launched: 2
                    ->  Partial GroupAggregate
                          ->  Sort
                                ->  Parallel Seq Scan on transactions  (actual time=1.359..19.231 rows=23 loops=3)
                                      Filter: ((sender_id = '00000000-0000-0000-0000-000000000001'::uuid) AND ((status)::text = 'COMPLETED'::text) AND (created_at >= (now() - '30 days'::interval)))
                                      Rows Removed by Filter: 333310
                                      Buffers: shared hit=16110 read=260 written=94
Planning Time: 0.978 ms
Execution Time: 29.308 ms
```

### Raw `EXPLAIN (ANALYZE, BUFFERS)` — With Composite Index

```text
WindowAgg  (cost=211.03..214.48 rows=53 width=104) (actual time=0.209..0.317 rows=28 loops=1)
  Buffers: shared hit=68 read=4
  ->  WindowAgg  (cost=211.03..213.42 rows=53 width=72) (actual time=0.201..0.246 rows=28 loops=1)
        Buffers: shared hit=68 read=4
        ->  GroupAggregate  (cost=211.03..212.62 rows=53 width=40) (actual time=0.188..0.212 rows=28 loops=1)
              ->  Sort
                    ->  Bitmap Heap Scan on transactions  (actual time=0.053..0.160 rows=69 loops=1)
                          Heap Blocks: exact=69
                          ->  Bitmap Index Scan on ix_bench_tx_sender_status_created  (actual time=0.039..0.039 rows=69 loops=1)
                                Index Cond: ((sender_id = '00000000-0000-0000-0000-000000000001'::uuid) AND ((status)::text = 'COMPLETED'::text) AND (created_at >= (now() - '30 days'::interval)))
Planning Time: 0.346 ms
Execution Time: 0.413 ms
```

---

## 2. Locust Load Test Results (Headless)

- **Command**:
  ```powershell
  uv run locust --headless -u 20 -r 5 -t 15s --host http://127.0.0.1:8000
  ```
- **Profile**: 20 concurrent users, spawn rate 5 users/sec, duration 15s (`locustfile.py`).

| Endpoint | Requests | Failures | RPS | p50 (ms) | p95 (ms) | Max (ms) |
|---|---|---|---|---|---|---|
| `GET /api/v1/wallet/me` | 150 | 0 (0.00%) | 11.20 | 6 | 150 | 248 |
| `POST /api/v1/payments` | 121 | 0 (0.00%) | 9.03 | 13 | 190 | 555 |
| `GET /api/v1/payments` | 118 | 0 (0.00%) | 8.81 | 8 | 130 | 400 |
| `GET /api/v1/analytics/spending-summary` | 42 | 0 (0.00%) | 3.14 | 8 | 130 | 290 |
| `POST /api/v1/auth/register` | 40 | 0 (0.00%) | 2.99 | 240 | 360 | 390 |
| `POST /api/v1/auth/login` | 20 | 0 (0.00%) | 1.49 | 240 | 250 | 250 |
| **Aggregated** | **491** | **0 (0.00%)** | **36.65** | **10** | **260** | **555** |
