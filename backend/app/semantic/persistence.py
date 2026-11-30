import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.db.models import DataSource, SemanticDataset
from app.semantic.registry import DatasetDefinition, SemanticRegistry


class SemanticDatasetUpsert(BaseModel):
    data_source_id: uuid.UUID
    definition: DatasetDefinition
    status: Literal["draft", "published"] = "published"


class SemanticDatasetOut(BaseModel):
    id: uuid.UUID
    data_source_id: uuid.UUID
    status: str
    version: int
    definition: DatasetDefinition
    created_at: datetime
    updated_at: datetime


def validate_definition(definition: DatasetDefinition) -> None:
    registry = SemanticRegistry()
    registry.register(definition)  # cross-field validation lives in the registry


def create_dataset(
    db: Session,
    *,
    workspace_id: uuid.UUID,
    source: DataSource,
    user_id: uuid.UUID,
    body: SemanticDatasetUpsert,
) -> SemanticDataset:
    definition = body.definition.model_copy(update={"version": "1"})
    validate_definition(definition)
    record = SemanticDataset(
        workspace_id=workspace_id,
        data_source_id=source.id,
        name=definition.name,
        status=body.status,
        version=1,
        definition=definition.model_dump(mode="json"),
        created_by=user_id,
    )
    db.add(record)
    return record


def update_dataset(
    db: Session, record: SemanticDataset, source: DataSource, body: SemanticDatasetUpsert
) -> SemanticDataset:
    if body.definition.name != record.name:
        raise ValueError("A dataset's stable identifier cannot be changed")
    version = record.version + 1
    definition = body.definition.model_copy(update={"version": str(version)})
    validate_definition(definition)
    record.data_source_id = source.id
    record.status = body.status
    record.version = version
    record.definition = definition.model_dump(mode="json")
    return record


def out(record: SemanticDataset) -> SemanticDatasetOut:
    return SemanticDatasetOut(
        id=record.id,
        data_source_id=record.data_source_id,
        status=record.status,
        version=record.version,
        definition=DatasetDefinition.model_validate(record.definition),
        created_at=record.created_at,
        updated_at=record.updated_at,
    )


def list_datasets(
    db: Session, workspace_id: uuid.UUID, *, published_only: bool = False
) -> list[SemanticDataset]:
    query = (
        select(SemanticDataset)
        .where(SemanticDataset.workspace_id == workspace_id)
        .options(joinedload(SemanticDataset.data_source))
        .order_by(SemanticDataset.name)
    )
    if published_only:
        query = query.where(SemanticDataset.status == "published")
    return list(db.execute(query).scalars())


def get_dataset(
    db: Session, workspace_id: uuid.UUID, name: str, *, published_only: bool = True
) -> SemanticDataset | None:
    query = (
        select(SemanticDataset)
        .where(SemanticDataset.workspace_id == workspace_id, SemanticDataset.name == name)
        .options(joinedload(SemanticDataset.data_source))
    )
    if published_only:
        query = query.where(SemanticDataset.status == "published")
    return db.execute(query).scalar_one_or_none()
