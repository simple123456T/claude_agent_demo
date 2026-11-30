import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.service import record_event
from app.core.config import Settings, get_settings
from app.core.crypto import SecretKeyError
from app.datasources import service as source_service
from app.datasources.schemas import DataSourceOption
from app.db.models import DataSource, SemanticDataset
from app.db.session import get_db
from app.semantic import persistence
from app.semantic.persistence import SemanticDatasetOut, SemanticDatasetUpsert
from app.workspaces.dependencies import WorkspaceContext, require_workspace_permission
from app.workspaces.permissions import Permission

router = APIRouter(prefix="/workspaces/{workspace_id}/semantic-datasets", tags=["semantics"])


def _error(code: int, message: str) -> HTTPException:
    return HTTPException(status_code=code, detail=message)


def get_record(dataset_id: uuid.UUID, ctx: WorkspaceContext, db: Session) -> SemanticDataset:
    record = db.get(SemanticDataset, dataset_id)
    if record is None or record.workspace_id != ctx.workspace.id:
        raise _error(status.HTTP_404_NOT_FOUND, "Semantic dataset not found")
    return record


def get_source(source_id: uuid.UUID, ctx: WorkspaceContext, db: Session) -> DataSource:
    source = db.get(DataSource, source_id)
    if source is None or source.workspace_id != ctx.workspace.id:
        raise _error(status.HTTP_404_NOT_FOUND, "Data source not found")
    return source


def audit(
    db: Session,
    ctx: WorkspaceContext,
    action: str,
    record: SemanticDataset,
) -> None:
    record_event(
        db,
        action=action,
        actor_user_id=ctx.user.id,
        actor_subject=ctx.user.subject,
        workspace_id=ctx.workspace.id,
        target_type="semantic_dataset",
        target_id=str(record.id),
        request_id=ctx.request_id,
        details={
            "name": record.name,
            "status": record.status,
            "version": record.version,
            "data_source_id": str(record.data_source_id),
        },
    )


@router.get("/sources", response_model=list[DataSourceOption])
def source_options(
    ctx: WorkspaceContext = Depends(require_workspace_permission(Permission.SEMANTIC_MANAGE)),
    db: Session = Depends(get_db),
) -> list[DataSourceOption]:
    """Stewards see references only; hosts, usernames and passwords stay in connection admin."""

    sources = db.execute(
        select(DataSource)
        .where(DataSource.workspace_id == ctx.workspace.id)
        .order_by(DataSource.name)
    ).scalars()
    settings = get_settings()
    return [
        DataSourceOption(
            id=source.id,
            name=source.name,
            engine=source.engine,
            schemas=source_service.decrypt_config(settings, source)["schemas"],
        )
        for source in sources
    ]


@router.get("", response_model=list[SemanticDatasetOut])
def list_datasets(
    ctx: WorkspaceContext = Depends(require_workspace_permission(Permission.SEMANTIC_MANAGE)),
    db: Session = Depends(get_db),
) -> list[SemanticDatasetOut]:
    return [persistence.out(row) for row in persistence.list_datasets(db, ctx.workspace.id)]


@router.post("", response_model=SemanticDatasetOut, status_code=status.HTTP_201_CREATED)
def create_dataset(
    body: SemanticDatasetUpsert,
    ctx: WorkspaceContext = Depends(require_workspace_permission(Permission.SEMANTIC_MANAGE)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SemanticDatasetOut:
    source = get_source(body.data_source_id, ctx, db)
    try:
        source_service.validate_dataset_columns(settings, source, body.definition)
        record = persistence.create_dataset(
            db,
            workspace_id=ctx.workspace.id,
            source=source,
            user_id=ctx.user.id,
            body=body,
        )
        db.flush()
        audit(db, ctx, "semantic.create", record)
        db.commit()
        return persistence.out(record)
    except ValueError as exc:
        db.rollback()
        raise _error(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except (source_service.DataSourceError, SecretKeyError) as exc:
        db.rollback()
        raise _error(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        raise _error(status.HTTP_409_CONFLICT, "Dataset name already exists") from exc


@router.put("/{dataset_id}", response_model=SemanticDatasetOut)
def update_dataset(
    dataset_id: uuid.UUID,
    body: SemanticDatasetUpsert,
    ctx: WorkspaceContext = Depends(require_workspace_permission(Permission.SEMANTIC_MANAGE)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> SemanticDatasetOut:
    record = get_record(dataset_id, ctx, db)
    source = get_source(body.data_source_id, ctx, db)
    try:
        source_service.validate_dataset_columns(settings, source, body.definition)
        persistence.update_dataset(db, record, source, body)
        record.updated_at = datetime.now(UTC)
        db.flush()
        audit(db, ctx, "semantic.update", record)
        db.commit()
        return persistence.out(record)
    except ValueError as exc:
        db.rollback()
        raise _error(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except (source_service.DataSourceError, SecretKeyError) as exc:
        db.rollback()
        raise _error(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        raise _error(status.HTTP_409_CONFLICT, "Dataset name already exists") from exc


@router.delete("/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_dataset(
    dataset_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_permission(Permission.SEMANTIC_MANAGE)),
    db: Session = Depends(get_db),
) -> Response:
    record = get_record(dataset_id, ctx, db)
    audit(db, ctx, "semantic.delete", record)
    db.delete(record)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
