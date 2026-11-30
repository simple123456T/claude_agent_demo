import uuid

from sqlalchemy import select
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.datasources.schemas import DataSourceCreate, DataSourceUpdate
from app.datasources.service import create_record, update_record
from app.db.models import DataSource, SemanticDataset, Workspace
from app.demo.dataset import build_demo_dataset
from app.semantic.persistence import SemanticDatasetUpsert, create_dataset

DEMO_SOURCE_NAME = "演示 PostgreSQL"


def control_plane_source_input(settings: Settings, schema: str) -> DataSourceCreate:
    """Build a loopback demo connection from the configured development PostgreSQL."""

    url = make_url(settings.sqlalchemy_database_url)
    return DataSourceCreate(
        name=DEMO_SOURCE_NAME,
        engine="postgres",
        host=url.host or "127.0.0.1",
        port=url.port or 5432,
        database=url.database or "postgres",
        username=url.username or "postgres",
        password=url.password or "",
        schemas=[schema],
    )


def ensure_demo_metadata(
    db: Session,
    settings: Settings,
    workspace: Workspace,
    *,
    actor_user_id: uuid.UUID,
    schema: str,
) -> SemanticDataset:
    """Register the demo as an ordinary governed source + published dataset (idempotent)."""

    body = control_plane_source_input(settings, schema)
    source = db.execute(
        select(DataSource).where(
            DataSource.workspace_id == workspace.id, DataSource.name == DEMO_SOURCE_NAME
        )
    ).scalar_one_or_none()
    if source is None:
        source = create_record(
            db, settings, workspace_id=workspace.id, user_id=actor_user_id, body=body
        )
    else:
        update_record(
            db,
            settings,
            source,
            DataSourceUpdate(
                host=body.host,
                port=body.port,
                database=body.database,
                username=body.username,
                password=body.password,
                schemas=body.schemas,
            ),
        )

    definition = build_demo_dataset(schema)
    record = db.execute(
        select(SemanticDataset).where(
            SemanticDataset.workspace_id == workspace.id,
            SemanticDataset.name == definition.name,
        )
    ).scalar_one_or_none()
    if record is None:
        record = create_dataset(
            db,
            workspace_id=workspace.id,
            source=source,
            user_id=actor_user_id,
            body=SemanticDatasetUpsert(
                data_source_id=source.id, definition=definition, status="published"
            ),
        )
    elif record.data_source_id != source.id or record.status != "published":
        record.data_source_id = source.id
        record.status = "published"
        record.version += 1
        record.definition = definition.model_copy(
            update={"version": str(record.version)}
        ).model_dump(mode="json")
    db.flush()
    return record
