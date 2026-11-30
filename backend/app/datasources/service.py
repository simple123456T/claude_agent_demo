import logging
import threading
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import URL, Engine
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.crypto import decrypt_json, encrypt_json
from app.datasources.schemas import (
    DEFAULT_PORTS,
    DataSourceCatalog,
    DataSourceCreate,
    DataSourceOut,
    DataSourceUpdate,
    TableColumn,
    TableInfo,
)
from app.db.models import DataSource

logger = logging.getLogger(__name__)
DRIVERS = {
    "postgres": "postgresql+psycopg",
    "mysql": "mysql+pymysql",
    "clickhouse": "clickhouse+http",
}
DIALECTS = {"postgres": "postgres", "mysql": "mysql", "clickhouse": "clickhouse"}


class DataSourceError(Exception):
    """Base error that is safe to translate into a generic client-facing message."""


class HostNotAllowed(DataSourceError):
    pass


class ConnectionFailed(DataSourceError):
    pass


class MetadataError(DataSourceError):
    pass


def default_schemas(engine: str, database: str) -> list[str]:
    return ["public"] if engine == "postgres" else [database]


def config_from_input(body: DataSourceCreate) -> dict[str, Any]:
    return {
        "host": body.host,
        "port": body.port or DEFAULT_PORTS[body.engine],
        "database": body.database,
        "username": body.username,
        "password": body.password.get_secret_value(),
        "schemas": body.schemas or default_schemas(body.engine, body.database),
    }


def decrypt_config(settings: Settings, record: DataSource) -> dict[str, Any]:
    config = decrypt_json(settings, record.config_encrypted, context=str(record.id))
    host = config.get("host")
    if not isinstance(host, str):
        raise DataSourceError("Stored connection configuration is malformed")
    require_allowed_host(settings, host)
    return config


def require_allowed_host(settings: Settings, host: str) -> None:
    # Exact-host allowlist. Production egress must additionally enforce DNS/IP destinations at
    # the network layer; host header checks alone do not stop DNS rebinding.
    if host.lower().rstrip(".") not in settings.allowed_data_source_hosts:
        raise HostNotAllowed(f"Host is not in DATA_SOURCE_ALLOWED_HOSTS: {host}")


def connection_url(engine_name: str, config: dict[str, Any]) -> URL:
    return URL.create(
        DRIVERS[engine_name],
        username=str(config["username"]),
        password=str(config["password"]),
        host=str(config["host"]),
        port=int(config["port"]),
        database=str(config["database"]),
    )


def build_source_engine(
    engine_name: str, config: dict[str, Any], *, connect_timeout: float = 3
) -> Engine:
    timeout = max(1, int(connect_timeout))
    options: dict[str, Any] = {"pool_pre_ping": True, "pool_size": 2, "max_overflow": 2}
    if engine_name == "postgres":
        options["connect_args"] = {"connect_timeout": timeout}
    elif engine_name == "mysql":
        options["connect_args"] = {"connect_timeout": timeout, "read_timeout": timeout + 15}
    else:
        options["connect_args"] = {"connect_timeout": timeout, "send_receive_timeout": timeout + 15}
    return create_engine(connection_url(engine_name, config), **options)


class SourceEngineManager:
    """Small cache invalidated by the record's update timestamp, including credential rotation."""

    def __init__(self) -> None:
        self._engines: dict[tuple[Any, datetime], Engine] = {}
        self._lock = threading.Lock()

    def get(self, settings: Settings, record: DataSource) -> Engine:
        key = (record.id, record.updated_at)
        with self._lock:
            engine = self._engines.get(key)
            if engine is not None:
                return engine
            config = decrypt_config(settings, record)
            engine = build_source_engine(
                record.engine, config, connect_timeout=settings.db_connect_timeout
            )
            for old_key, old_engine in list(self._engines.items()):
                if old_key[0] == record.id:
                    old_engine.dispose()
                    del self._engines[old_key]
            self._engines[key] = engine
            return engine

    def remove(self, source_id: Any) -> None:
        with self._lock:
            for key, engine in list(self._engines.items()):
                if key[0] == source_id:
                    engine.dispose()
                    del self._engines[key]

    def dispose_all(self) -> None:
        with self._lock:
            for engine in self._engines.values():
                engine.dispose()
            self._engines.clear()


source_engines = SourceEngineManager()


def source_out(settings: Settings, record: DataSource) -> DataSourceOut:
    config = decrypt_config(settings, record)
    return DataSourceOut(
        id=record.id,
        name=record.name,
        engine=record.engine,
        host=config["host"],
        port=config["port"],
        database=config["database"],
        username=config["username"],
        schemas=config["schemas"],
        last_tested_at=record.last_tested_at,
        last_test_ok=record.last_test_ok,
        last_test_error=record.last_test_error,
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def create_record(
    db: Session, settings: Settings, *, workspace_id, user_id, body: DataSourceCreate
) -> DataSource:
    require_allowed_host(settings, body.host)
    record = DataSource(
        workspace_id=workspace_id,
        id=uuid.uuid4(),
        name=body.name,
        engine=body.engine,
        created_by=user_id,
    )
    # Bind ciphertext to a client-generated UUID before the first INSERT.
    record.config_encrypted = encrypt_json(
        settings, config_from_input(body), context=str(record.id)
    )
    db.add(record)
    db.flush()
    return record


def update_record(
    db: Session, settings: Settings, record: DataSource, body: DataSourceUpdate
) -> DataSource:
    config = decrypt_config(settings, record)
    values = body.model_dump(exclude_unset=True)
    if "name" in values:
        record.name = values["name"]
    for field in ("host", "port", "database", "username", "schemas"):
        if field in values and values[field] is not None:
            config[field] = values[field]
    if body.password is not None:
        config["password"] = body.password.get_secret_value()
    if body.host is not None:
        require_allowed_host(settings, body.host)
    # Empty schemas in an update means reset to the engine default, not every schema.
    if not config["schemas"]:
        config["schemas"] = default_schemas(record.engine, config["database"])
    record.config_encrypted = encrypt_json(settings, config, context=str(record.id))
    record.updated_at = datetime.now(UTC)
    record.last_tested_at = None
    record.last_test_ok = None
    record.last_test_error = None
    db.flush()
    return record


def test_connection(settings: Settings, record: DataSource) -> tuple[bool, int, str | None]:
    started = time.perf_counter()
    try:
        engine = source_engines.get(settings, record)
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True, round((time.perf_counter() - started) * 1000), None
    except Exception as exc:  # driver messages may contain a URL with credentials
        logger.info("Data-source connection test failed for %s: %s", record.id, type(exc).__name__)
        return False, round((time.perf_counter() - started) * 1000), type(exc).__name__


def read_catalog(settings: Settings, record: DataSource) -> DataSourceCatalog:
    """Read only schemas explicitly assigned to this connection; never sample business rows."""

    config = decrypt_config(settings, record)
    engine = source_engines.get(settings, record)
    tables: list[TableInfo] = []
    truncated = False
    try:
        inspector = inspect(engine)
        for schema in config["schemas"]:
            for table in inspector.get_table_names(schema=schema):
                if len(tables) >= 200:
                    truncated = True
                    break
                columns = [
                    TableColumn(
                        name=column["name"], type=str(column["type"]), nullable=column["nullable"]
                    )
                    for column in inspector.get_columns(table, schema=schema)[:100]
                ]
                tables.append(TableInfo(schema_name=schema, table=table, columns=columns))
            if truncated:
                break
        return DataSourceCatalog(tables=tables, truncated=truncated)
    except Exception as exc:
        logger.info("Metadata read failed for %s: %s", record.id, type(exc).__name__)
        raise MetadataError(type(exc).__name__) from exc


def validate_dataset_columns(settings: Settings, record: DataSource, definition) -> None:
    """A published semantic definition may only reference real columns in an allowed schema."""

    config = decrypt_config(settings, record)
    if definition.schema_name not in config["schemas"]:
        raise MetadataError("The dataset schema is not allowed by this data source")
    engine = source_engines.get(settings, record)
    try:
        available = {
            column["name"]
            for column in inspect(engine).get_columns(
                definition.table, schema=definition.schema_name
            )
        }
    except Exception as exc:
        raise MetadataError("Cannot read the selected table's metadata") from exc
    if not available:
        raise MetadataError("The selected table does not exist or has no readable columns")
    unknown = sorted(set(definition.columns) - available)
    if unknown:
        raise MetadataError(f"Columns not present in the selected table: {', '.join(unknown)}")
