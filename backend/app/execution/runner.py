import time
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import psycopg
from sqlalchemy.engine import Engine

from app.execution.sql_guard import validate_read_only


class QueryTimeout(Exception):
    """The statement exceeded its time budget and was cancelled by the database."""


class QueryExecutionError(Exception):
    """The database rejected or failed the statement."""


@dataclass(frozen=True)
class RawResult:
    rows: list[list[Any]]
    elapsed_ms: int


def run_read_only(
    engine: Engine,
    sql: str,
    *,
    dialect: str = "postgres",
    max_rows: int = 500,
    timeout_ms: int = 15000,
) -> RawResult:
    """Execute one validated statement with engine-specific read-only/time limits.

    Uses the raw DBAPI cursor without parameters: compiled SQL carries literals inline, and
    SQLAlchemy ``text()`` would misinterpret ``:name`` and ``%`` inside user filter values.
    """

    if dialect not in {"postgres", "mysql", "clickhouse"}:
        raise QueryExecutionError("Unsupported query dialect")
    validate_read_only(sql, dialect, max_rows=max_rows)
    started = time.perf_counter()
    connection = engine.raw_connection()
    try:
        cursor = connection.cursor()
        try:
            if dialect == "postgres":
                cursor.execute("SET TRANSACTION READ ONLY")
                cursor.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
                cursor.execute(sql)
            elif dialect == "mysql":
                # MySQL's per-SELECT timer is milliseconds. START TRANSACTION READ ONLY is a
                # second boundary in addition to the application AST check and DB account.
                cursor.execute(f"SET SESSION MAX_EXECUTION_TIME = {int(timeout_ms)}")
                cursor.execute("START TRANSACTION READ ONLY")
                cursor.execute(sql)
            else:
                # clickhouse-driver accepts per-query settings; there is no SQL transaction.
                cursor.execute(
                    sql,
                    settings={
                        "readonly": 1,
                        "max_execution_time": max(1, (int(timeout_ms) + 999) // 1000),
                    },
                )
            rows = [list(row) for row in cursor.fetchall()]
        finally:
            cursor.close()
    except psycopg.errors.QueryCanceled as exc:
        raise QueryTimeout() from exc
    except TimeoutError as exc:
        raise QueryTimeout() from exc
    except Exception as exc:
        # Driver messages can contain connection URLs or SQL values; expose only the class.
        if _is_driver_timeout(exc):
            raise QueryTimeout() from exc
        raise QueryExecutionError(type(exc).__name__) from exc
    finally:
        connection.close()  # pooled transactions are rolled back on return
    return RawResult(rows=rows, elapsed_ms=round((time.perf_counter() - started) * 1000))


def _is_driver_timeout(exc: Exception) -> bool:
    if isinstance(exc, psycopg.Error):
        return False
    args = getattr(exc, "args", ())
    # MySQL error 3024: query execution was interrupted by MAX_EXECUTION_TIME.
    if args and args[0] == 3024:
        return True
    return "timeout" in type(exc).__name__.lower() or "timedout" in type(exc).__name__.lower()


def to_json_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, float):
        return value
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    return str(value)
