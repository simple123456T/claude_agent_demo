"""Real PostgreSQL tests for managed connections and persisted semantic datasets."""

import uuid

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.db.models import AuditEvent, DataSource
from app.demo.dataset import build_demo_dataset
from app.demo.metadata import control_plane_source_input

pytestmark = pytest.mark.postgres


@pytest.fixture
def ws(client, auth, unique):
    created = client.post(
        "/api/v1/workspaces",
        json={"slug": unique("sources"), "name": "数据源测试"},
        headers=auth("bootstrap-admin"),
    )
    assert created.status_code == 201
    ws_id = created.json()["id"]
    roles = {}
    for label, role in (("steward", "steward"), ("analyst", "analyst"), ("viewer", "viewer")):
        subject = unique(label)
        response = client.put(
            f"/api/v1/workspaces/{ws_id}/members",
            json={"subject": subject, "role": role},
            headers=auth("bootstrap-admin"),
        )
        assert response.status_code == 200
        roles[label] = subject
    return {"id": ws_id, **roles, "admin": "bootstrap-admin"}


def source_payload(demo_schema, name):
    body = control_plane_source_input(get_settings(), demo_schema)
    payload = body.model_dump(mode="json")
    payload["password"] = body.password.get_secret_value()
    payload["name"] = name
    return payload


def create_source(client, auth, ws, demo_schema, name="测试 PG"):
    return client.post(
        f"/api/v1/workspaces/{ws['id']}/data-sources",
        json=source_payload(demo_schema, name),
        headers=auth(ws["admin"]),
    )


def test_connection_lifecycle_encrypted_at_rest_and_real_metadata(client, auth, ws, demo_schema, db):
    payload = source_payload(demo_schema, "主销售库")
    secret = payload["password"]

    created = client.post(
        f"/api/v1/workspaces/{ws['id']}/data-sources", json=payload, headers=auth(ws["admin"])
    )

    assert created.status_code == 201, created.text
    body = created.json()
    assert body["engine"] == "postgres" and body["schemas"] == [demo_schema]
    assert "password" not in body and "config_encrypted" not in body
    assert secret not in created.text

    stored = db.get(DataSource, uuid.UUID(body["id"]))
    assert isinstance(stored.config_encrypted, bytes)
    assert secret.encode() not in stored.config_encrypted

    tested = client.post(
        f"/api/v1/workspaces/{ws['id']}/data-sources/{body['id']}/test", headers=auth(ws["admin"])
    )
    assert tested.status_code == 200
    assert tested.json()["ok"] is True
    assert tested.json()["error"] is None

    catalog = client.get(
        f"/api/v1/workspaces/{ws['id']}/data-sources/{body['id']}/catalog", headers=auth(ws["admin"])
    )
    assert catalog.status_code == 200, catalog.text
    table = next(t for t in catalog.json()["tables"] if t["table"] == "demo_sales")
    assert table["schema_name"] == demo_schema
    assert {c["name"] for c in table["columns"]} >= {"region", "amount", "order_month"}

    listed = client.get(f"/api/v1/workspaces/{ws['id']}/data-sources", headers=auth(ws["admin"]))
    assert listed.status_code == 200
    assert secret not in listed.text


def test_update_without_password_retains_working_credentials(client, auth, ws, demo_schema):
    source = create_source(client, auth, ws, demo_schema).json()
    base = f"/api/v1/workspaces/{ws['id']}/data-sources/{source['id']}"

    updated = client.put(base, json={"name": "改名后的数据源"}, headers=auth(ws["admin"]))
    tested = client.post(base + "/test", headers=auth(ws["admin"]))

    assert updated.status_code == 200
    assert updated.json()["name"] == "改名后的数据源"
    assert updated.json()["last_test_ok"] is None, "editing invalidates the old health result"
    assert tested.json()["ok"] is True


def test_unallowed_host_is_rejected_before_connecting(client, auth, ws, demo_schema):
    payload = source_payload(demo_schema, "外网")
    payload["host"] = "example.com"

    response = client.post(
        f"/api/v1/workspaces/{ws['id']}/data-sources", json=payload, headers=auth(ws["admin"])
    )

    assert response.status_code == 422
    assert "DATA_SOURCE_ALLOWED_HOSTS" in response.text


@pytest.mark.parametrize("who", ["steward", "analyst", "viewer"])
def test_non_admins_cannot_manage_connections(client, auth, ws, demo_schema, who):
    response = client.post(
        f"/api/v1/workspaces/{ws['id']}/data-sources",
        json=source_payload(demo_schema, "越权"),
        headers=auth(ws[who]),
    )

    assert response.status_code == 403


def test_steward_gets_safe_source_options_and_catalog_but_analyst_cannot(
    client, auth, ws, demo_schema
):
    source = create_source(client, auth, ws, demo_schema).json()

    options = client.get(
        f"/api/v1/workspaces/{ws['id']}/semantic-datasets/sources",
        headers=auth(ws["steward"]),
    )
    catalog = client.get(
        f"/api/v1/workspaces/{ws['id']}/data-sources/{source['id']}/catalog",
        headers=auth(ws["steward"]),
    )
    forbidden_options = client.get(
        f"/api/v1/workspaces/{ws['id']}/semantic-datasets/sources",
        headers=auth(ws["analyst"]),
    )
    forbidden_catalog = client.get(
        f"/api/v1/workspaces/{ws['id']}/data-sources/{source['id']}/catalog",
        headers=auth(ws["analyst"]),
    )

    assert options.status_code == 200
    assert options.json() == [
        {"id": source["id"], "name": source["name"], "engine": "postgres", "schemas": [demo_schema]}
    ]
    assert "host" not in options.text and "username" not in options.text
    assert catalog.status_code == 200
    assert forbidden_options.status_code == 403
    assert forbidden_catalog.status_code == 403


def test_source_from_another_workspace_is_not_found(client, auth, ws, demo_schema, unique):
    source = create_source(client, auth, ws, demo_schema).json()
    other = client.post(
        "/api/v1/workspaces",
        json={"slug": unique("other"), "name": "另一个"},
        headers=auth(ws["admin"]),
    ).json()

    response = client.get(
        f"/api/v1/workspaces/{other['id']}/data-sources/{source['id']}/catalog",
        headers=auth(ws["admin"]),
    )

    assert response.status_code == 404


def semantic_payload(source_id, demo_schema, status="published"):
    return {
        "data_source_id": source_id,
        "status": status,
        "definition": build_demo_dataset(demo_schema).model_dump(mode="json"),
    }


def test_steward_publishes_dataset_and_analyst_queries_it(client, auth, ws, demo_schema):
    source = create_source(client, auth, ws, demo_schema).json()
    semantic_url = f"/api/v1/workspaces/{ws['id']}/semantic-datasets"

    created = client.post(
        semantic_url, json=semantic_payload(source["id"], demo_schema), headers=auth(ws["steward"])
    )

    assert created.status_code == 201, created.text
    body = created.json()
    assert body["version"] == 1
    assert body["definition"]["version"] == "1"
    assert body["status"] == "published"
    assert body["definition"]["metrics"]["revenue"]["label"] == "销售额"

    datasets = client.get(f"/api/v1/workspaces/{ws['id']}/datasets", headers=auth(ws["analyst"]))
    assert datasets.status_code == 200
    assert datasets.json()[0]["label"] == "销售订单"

    answer = client.post(
        f"/api/v1/workspaces/{ws['id']}/ask",
        json={"query": {"dataset": "sales", "metrics": [{"name": "orders"}]}},
        headers=auth(ws["analyst"]),
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["rows"][0][0] > 1000
    assert answer.json()["evidence"]["semantic_version"] == "1"


def test_draft_is_not_queryable_until_published(client, auth, ws, demo_schema):
    source = create_source(client, auth, ws, demo_schema).json()
    semantic_url = f"/api/v1/workspaces/{ws['id']}/semantic-datasets"
    created = client.post(
        semantic_url,
        json=semantic_payload(source["id"], demo_schema, status="draft"),
        headers=auth(ws["steward"]),
    ).json()

    hidden = client.get(f"/api/v1/workspaces/{ws['id']}/datasets", headers=auth(ws["analyst"]))
    answer = client.post(
        f"/api/v1/workspaces/{ws['id']}/ask",
        json={"query": {"dataset": "sales", "metrics": [{"name": "orders"}]}},
        headers=auth(ws["analyst"]),
    )
    assert hidden.json() == []
    assert answer.status_code == 404

    published = client.put(
        semantic_url + f"/{created['id']}",
        json=semantic_payload(source["id"], demo_schema),
        headers=auth(ws["steward"]),
    )
    assert published.status_code == 200
    assert published.json()["version"] == 2
    assert published.json()["definition"]["version"] == "2"

    answer_after = client.post(
        f"/api/v1/workspaces/{ws['id']}/ask",
        json={"query": {"dataset": "sales", "metrics": [{"name": "orders"}]}},
        headers=auth(ws["analyst"]),
    )
    assert answer_after.status_code == 200
    assert answer_after.json()["evidence"]["semantic_version"] == "2"


def test_semantic_validation_rejects_nonexistent_columns_and_rename(client, auth, ws, demo_schema):
    source = create_source(client, auth, ws, demo_schema).json()
    semantic_url = f"/api/v1/workspaces/{ws['id']}/semantic-datasets"
    payload = semantic_payload(source["id"], demo_schema)
    payload["definition"]["columns"]["salary"] = {"name": "salary"}

    invalid = client.post(semantic_url, json=payload, headers=auth(ws["steward"]))
    assert invalid.status_code == 422
    assert "salary" in invalid.text

    valid = client.post(
        semantic_url, json=semantic_payload(source["id"], demo_schema), headers=auth(ws["steward"])
    ).json()
    renamed = semantic_payload(source["id"], demo_schema)
    renamed["definition"]["name"] = "different_name"
    response = client.put(
        semantic_url + f"/{valid['id']}", json=renamed, headers=auth(ws["steward"])
    )
    assert response.status_code == 422


def test_analyst_cannot_manage_semantics_and_cross_workspace_source_is_rejected(
    client, auth, ws, demo_schema, unique
):
    source = create_source(client, auth, ws, demo_schema).json()
    forbidden = client.post(
        f"/api/v1/workspaces/{ws['id']}/semantic-datasets",
        json=semantic_payload(source["id"], demo_schema),
        headers=auth(ws["analyst"]),
    )
    assert forbidden.status_code == 403

    other = client.post(
        "/api/v1/workspaces",
        json={"slug": unique("other"), "name": "其他"},
        headers=auth(ws["admin"]),
    ).json()
    cross = client.post(
        f"/api/v1/workspaces/{other['id']}/semantic-datasets",
        json=semantic_payload(source["id"], demo_schema),
        headers=auth(ws["admin"]),
    )
    assert cross.status_code == 404


def test_delete_dependencies_and_audits(client, auth, ws, demo_schema, db):
    source = create_source(client, auth, ws, demo_schema).json()
    semantic_url = f"/api/v1/workspaces/{ws['id']}/semantic-datasets"
    dataset = client.post(
        semantic_url,
        json=semantic_payload(source["id"], demo_schema),
        headers=auth(ws["steward"]),
    ).json()
    source_url = f"/api/v1/workspaces/{ws['id']}/data-sources/{source['id']}"
    client.post(source_url + "/test", headers=auth(ws["admin"]))

    blocked = client.delete(source_url, headers=auth(ws["admin"]))
    assert blocked.status_code == 409

    deleted_dataset = client.delete(semantic_url + f"/{dataset['id']}", headers=auth(ws["steward"]))
    deleted_source = client.delete(source_url, headers=auth(ws["admin"]))
    assert deleted_dataset.status_code == 204
    assert deleted_source.status_code == 204

    actions = db.execute(
        select(AuditEvent.action).where(AuditEvent.workspace_id == uuid.UUID(ws["id"]))
    ).scalars()
    assert {"datasource.create", "datasource.test", "semantic.create", "semantic.delete", "datasource.delete"} <= set(actions)
