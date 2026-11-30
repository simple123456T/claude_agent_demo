import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.core.crypto import SecretKeyError, decrypt_json, encrypt_json, generate_secret_key
from app.datasources.schemas import DataSourceCreate, normalize_host
from app.datasources.service import (
    HostNotAllowed,
    connection_url,
    default_schemas,
    require_allowed_host,
)


def settings(**overrides):
    return Settings(
        _env_file=None,
        database_url="postgresql://localhost/db",
        redis_url="redis://localhost/0",
        datagent_secret_key=generate_secret_key(),
        **overrides,
    )


def test_encrypted_json_roundtrip_without_exposing_password():
    config = settings()
    payload = {"host": "db.internal", "password": "p@ss:/%?#", "schemas": ["public"]}

    encrypted = encrypt_json(config, payload, context="source-1")

    assert isinstance(encrypted, bytes)
    assert b"p@ss" not in encrypted
    assert decrypt_json(config, encrypted, context="source-1") == payload


def test_ciphertext_is_random_and_bound_to_the_record():
    config = settings()
    payload = {"password": "same"}

    first = encrypt_json(config, payload, context="one")
    second = encrypt_json(config, payload, context="one")

    assert first != second
    with pytest.raises(SecretKeyError):
        decrypt_json(config, first, context="two")


def test_tampering_and_wrong_key_are_rejected():
    config = settings()
    encrypted = bytearray(encrypt_json(config, {"password": "x"}, context="one"))
    encrypted[-1] ^= 1

    with pytest.raises(SecretKeyError):
        decrypt_json(config, bytes(encrypted), context="one")
    with pytest.raises(SecretKeyError):
        decrypt_json(settings(), bytes(encrypted), context="one")


def test_missing_and_malformed_keys_fail_closed():
    base = Settings(
        _env_file=None, database_url="postgresql://x/y", redis_url="redis://x/0"
    )
    with pytest.raises(SecretKeyError):
        encrypt_json(base, {}, context="x")
    with pytest.raises(SecretKeyError):
        encrypt_json(base.model_copy(update={"datagent_secret_key": SecretStr("short")}), {}, context="x")


def test_host_normalization_rejects_urls_and_credentials():
    assert normalize_host(" DB.Internal. ") == "db.internal"
    assert normalize_host("[::1]") == "::1"
    for hostile in ("http://db.internal", "db.internal/path", "user@db.internal", "db internal"):
        with pytest.raises(ValueError):
            normalize_host(hostile)


def test_data_source_allowlist_defaults_by_environment():
    dev = settings(app_env="development")
    prod = settings(app_env="production")

    assert dev.allowed_data_source_hosts == frozenset({"127.0.0.1", "localhost", "::1"})
    assert prod.allowed_data_source_hosts == frozenset()
    require_allowed_host(dev, "localhost")
    with pytest.raises(HostNotAllowed, match="DATA_SOURCE_ALLOWED_HOSTS"):
        require_allowed_host(dev, "db.internal")
    with pytest.raises(HostNotAllowed):
        require_allowed_host(prod, "127.0.0.1")


def test_explicit_allowlist_uses_exact_normalized_hosts():
    config = settings(data_source_allowed_hosts="db.internal, 10.0.0.8")

    require_allowed_host(config, "db.internal.")
    require_allowed_host(config, "10.0.0.8")
    with pytest.raises(HostNotAllowed):
        require_allowed_host(config, "sub.db.internal")


@pytest.mark.parametrize(
    ("engine", "scheme", "port"),
    [
        ("postgres", "postgresql+psycopg", 5432),
        ("mysql", "mysql+pymysql", 3306),
        ("clickhouse", "clickhouse+http", 8123),
    ],
)
def test_connection_urls_select_the_right_driver_and_encode_credentials(engine, scheme, port):
    body = DataSourceCreate(
        name="test",
        engine=engine,
        host="localhost",
        database="analytics",
        username="reader",
        password="p@ss:/?#",
    )
    config = {
        "username": "reader",
        "password": "p@ss:/?#",
        "host": "localhost",
        "port": port,
        "database": "analytics",
    }

    url = connection_url(engine, config)

    assert url.drivername == scheme
    assert url.port == port
    assert url.database == "analytics"
    assert url.password == "p@ss:/?#"
    assert body.port == port
    assert default_schemas(engine, "analytics") == (["public"] if engine == "postgres" else ["analytics"])
