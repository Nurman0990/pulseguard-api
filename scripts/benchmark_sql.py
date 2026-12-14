import asyncio
import re
import time

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from app.core.config import settings

_TARGET_SENDER = "00000000-0000-0000-0000-000000000001"

_BENCH_QUERY = """
EXPLAIN (ANALYZE, BUFFERS)
WITH daily_spending AS (
    SELECT
        DATE(created_at AT TIME ZONE 'UTC') AS day,
        SUM(amount) AS daily_total,
        COUNT(*)::int AS tx_count
    FROM bench.transactions
    WHERE sender_id = '00000000-0000-0000-0000-000000000001'::uuid
      AND status = 'COMPLETED'
      AND created_at >= NOW() - INTERVAL '30 days'
    GROUP BY DATE(created_at AT TIME ZONE 'UTC')
)
SELECT
    day,
    daily_total,
    tx_count,
    ROUND(
        AVG(daily_total) OVER (
            ORDER BY day
            ROWS BETWEEN 6 PRECEDING AND CURRENT ROW
        ),
        2
    ) AS moving_avg_7d,
    daily_total - LAG(daily_total) OVER (ORDER BY day) AS delta_from_prev_day
FROM daily_spending
ORDER BY day ASC
"""


def _extract_execution_time_ms(plan_lines: list[str]) -> float:
    for line in reversed(plan_lines):
        match = re.search(r"Execution Time:\s+([\d.]+)\s+ms", line)
        if match:
            return float(match.group(1))
    raise RuntimeError("Could not parse Execution Time from EXPLAIN output")


async def run_benchmark() -> None:
    """Generate 1M rows in an isolated schema and compare EXPLAIN (ANALYZE, BUFFERS)."""
    engine = create_async_engine(settings.DATABASE_URL, poolclass=NullPool)
    try:
        async with engine.begin() as conn:
            await conn.execute(text("DROP SCHEMA IF EXISTS bench CASCADE"))
            await conn.execute(text("CREATE SCHEMA bench"))
            await conn.execute(
                text("""
                CREATE TABLE bench.transactions (
                    id UUID NOT NULL,
                    idempotency_key VARCHAR(255) NOT NULL,
                    sender_id UUID NOT NULL,
                    recipient_id UUID NOT NULL,
                    amount NUMERIC(18, 2) NOT NULL,
                    currency CHAR(3) NOT NULL,
                    status VARCHAR(32) NOT NULL,
                    created_at TIMESTAMPTZ NOT NULL,
                    updated_at TIMESTAMPTZ NOT NULL
                )
                """)
            )

            t0 = time.perf_counter()
            await conn.execute(
                text("""
                INSERT INTO bench.transactions (
                    id, idempotency_key, sender_id, recipient_id,
                    amount, currency, status, created_at, updated_at
                )
                SELECT
                    gen_random_uuid(),
                    'bench-' || gs::text,
                    ('00000000-0000-0000-0000-' || LPAD(((gs % 5000) + 1)::text, 12, '0'))::uuid,
                    ('00000000-0000-0000-0001-' || LPAD(((gs % 5000) + 1)::text, 12, '0'))::uuid,
                    ROUND(((random() * 49000) + 100)::numeric, 2),
                    'KZT',
                    CASE WHEN gs % 10 < 8 THEN 'COMPLETED' ELSE 'REJECTED' END,
                    NOW() - (random() * INTERVAL '90 days'),
                    NOW()
                FROM generate_series(1, 1000000) AS gs
                """)
            )
            insert_elapsed = time.perf_counter() - t0
            print(f"Inserted 1,000,000 rows in {insert_elapsed:.2f}s")

        async with engine.connect() as conn:
            autocommit_conn = await conn.execution_options(isolation_level="AUTOCOMMIT")
            await autocommit_conn.execute(text("ANALYZE bench.transactions"))

            res_no_idx = await autocommit_conn.execute(text(_BENCH_QUERY))
            plan_no_idx = [row[0] for row in res_no_idx.all()]
            time_no_idx = _extract_execution_time_ms(plan_no_idx)

            print("\n=== EXPLAIN (ANALYZE, BUFFERS) WITHOUT INDEX ===")
            print("\n".join(plan_no_idx))

            t_idx = time.perf_counter()
            await autocommit_conn.execute(
                text(
                    "CREATE INDEX ix_bench_tx_sender_status_created "
                    "ON bench.transactions (sender_id, status, created_at DESC)"
                )
            )
            await autocommit_conn.execute(text("ANALYZE bench.transactions"))
            idx_build_elapsed = time.perf_counter() - t_idx
            print(f"\nCreated composite index + ANALYZE in {idx_build_elapsed:.2f}s")

            res_with_idx = await autocommit_conn.execute(text(_BENCH_QUERY))
            plan_with_idx = [row[0] for row in res_with_idx.all()]
            time_with_idx = _extract_execution_time_ms(plan_with_idx)

            print("\n=== EXPLAIN (ANALYZE, BUFFERS) WITH INDEX ===")
            print("\n".join(plan_with_idx))

            speedup = time_no_idx / time_with_idx if time_with_idx > 0 else 0.0
            print(
                f"\nSUMMARY: without_index={time_no_idx:.3f} ms | "
                f"with_index={time_with_idx:.3f} ms | speedup={speedup:.1f}x"
            )
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("DROP SCHEMA IF EXISTS bench CASCADE"))
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run_benchmark())
