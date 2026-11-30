import ipaddress
import re
import uuid
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

EngineName = Literal["postgres", "mysql", "clickhouse"]
ENGINE_LABELS = {"postgres": "PostgreSQL", "mysql": "MySQL", "clickhouse": "ClickHouse"}
DEFAULT_PORTS = {"postgres": 5432, "mysql": 3306, "clickhouse": 8123}
IDENTIFIER = r"^[A-Za-z_][A-Za-z0-9_]{0,62}$"
HOST_LABEL = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def normalize_host(value: str) -> str:
    host = value.strip().lower().rstrip(".")
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    try:
        return ipaddress.ip_address(host).compressed
    except ValueError:
        pass
    if len(host) > 253 or not all(HOST_LABEL.fullmatch(part) for part in host.split(".")):
        raise ValueError("Invalid host name")
    return host


class DataSourceCreate(StrictInput):
    name: str = Field(min_length=1, max_length=80)
    engine: EngineName
    host: str = Field(min_length=1, max_length=253)
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str = Field(min_length=1, max_length=63, pattern=IDENTIFIER)
    username: str = Field(min_length=1, max_length=128)
    password: SecretStr = Field(min_length=1, max_length=512)
    # Empty selects the engine default: `public` for PG and `database` for MySQL/CK.
    schemas: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("host")
    @classmethod
    def valid_host(cls, value: str) -> str:
        return normalize_host(value)

    @field_validator("schemas")
    @classmethod
    def valid_schemas(cls, value: list[str]) -> list[str]:
        result = list(dict.fromkeys(value))
        for schema in result:
            if not re.fullmatch(IDENTIFIER, schema):
                raise ValueError(f"Invalid schema name: {schema!r}")
        return result

    @model_validator(mode="after")
    def default_port(self) -> Self:
        if self.port is None:
            self.port = DEFAULT_PORTS[self.engine]
        return self


class DataSourceUpdate(StrictInput):
    name: str | None = Field(default=None, min_length=1, max_length=80)
    host: str | None = Field(default=None, min_length=1, max_length=253)
    port: int | None = Field(default=None, ge=1, le=65535)
    database: str | None = Field(default=None, min_length=1, max_length=63, pattern=IDENTIFIER)
    username: str | None = Field(default=None, min_length=1, max_length=128)
    # Empty/omitted password keeps the existing secret; otherwise replaces it.
    password: SecretStr | None = Field(default=None, min_length=1, max_length=512)
    schemas: list[str] | None = Field(default=None, max_length=20)

    @field_validator("host")
    @classmethod
    def valid_host(cls, value: str | None) -> str | None:
        return normalize_host(value) if value is not None else None

    @field_validator("schemas")
    @classmethod
    def valid_schemas(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        return DataSourceCreate.valid_schemas(value)


class DataSourceOut(BaseModel):
    id: uuid.UUID
    name: str
    engine: EngineName
    host: str
    port: int
    database: str
    username: str
    schemas: list[str]
    last_tested_at: datetime | None
    last_test_ok: bool | None
    last_test_error: str | None
    created_at: datetime
    updated_at: datetime


class TableColumn(BaseModel):
    name: str
    type: str
    nullable: bool


class TableInfo(BaseModel):
    schema_name: str
    table: str
    columns: list[TableColumn]


class DataSourceOption(BaseModel):
    """Safe reference shown to data stewards; no host, account or credential fields."""

    id: uuid.UUID
    name: str
    engine: EngineName
    schemas: list[str]


class DataSourceCatalog(BaseModel):
    tables: list[TableInfo]
    truncated: bool


class TestResult(BaseModel):
    ok: bool
    latency_ms: int
    error: str | None = None
