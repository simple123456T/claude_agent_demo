import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.service import record_event
from app.core.config import Settings, get_settings
from app.core.crypto import SecretKeyError
from app.datasources import service
from app.datasources.schemas import (
    DataSourceCatalog,
    DataSourceCreate,
    DataSourceOut,
    DataSourceUpdate,
    TestResult,
)
from app.db.models import DataSource, SemanticDataset
from app.db.session import get_db
from app.workspaces.dependencies import WorkspaceContext, require_workspace_permission
from app.workspaces.permissions import Permission

router = APIRouter(prefix="/workspaces/{workspace_id}/data-sources", tags=["data sources"])


def _error(code: int, message: str) -> HTTPException:
    return HTTPException(status_code=code, detail=message)


def get_source(
    source_id: uuid.UUID,
    ctx: WorkspaceContext,
    db: Session,
) -> DataSource:
    record = db.get(DataSource, source_id)
    # UUID existence is hidden when it belongs to another workspace.
    if record is None or record.workspace_id != ctx.workspace.id:
        raise _error(status.HTTP_404_NOT_FOUND, "Data source not found")
    return record


@router.get("", response_model=list[DataSourceOut])
def list_sources(
    ctx: WorkspaceContext = Depends(require_workspace_permission(Permission.DATASOURCE_MANAGE)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> list[DataSourceOut]:
    rows = db.execute(
        select(DataSource)
        .where(DataSource.workspace_id == ctx.workspace.id)
        .order_by(DataSource.name)
    ).scalars()
    try:
        return [service.source_out(settings, row) for row in rows]
    except SecretKeyError as exc:
        raise _error(status.HTTP_503_SERVICE_UNAVAILABLE, "Credential encryption is not configured") from exc


@router.post("", response_model=DataSourceOut, status_code=status.HTTP_201_CREATED)
def create_source(
    body: DataSourceCreate,
    ctx: WorkspaceContext = Depends(require_workspace_permission(Permission.DATASOURCE_MANAGE)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DataSourceOut:
    try:
        record = service.create_record(
            db, settings, workspace_id=ctx.workspace.id, user_id=ctx.user.id, body=body
        )
        record_event(
            db,
            action="datasource.create",
            actor_user_id=ctx.user.id,
            actor_subject=ctx.user.subject,
            workspace_id=ctx.workspace.id,
            target_type="data_source",
            target_id=str(record.id),
            request_id=ctx.request_id,
            details={"name": record.name, "engine": record.engine, "host": body.host},
        )
        db.commit()
        return service.source_out(settings, record)
    except service.HostNotAllowed as exc:
        db.rollback()
        raise _error(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except SecretKeyError as exc:
        db.rollback()
        raise _error(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        raise _error(status.HTTP_409_CONFLICT, "Data-source name already exists") from exc


@router.put("/{source_id}", response_model=DataSourceOut)
def update_source(
    source_id: uuid.UUID,
    body: DataSourceUpdate,
    ctx: WorkspaceContext = Depends(require_workspace_permission(Permission.DATASOURCE_MANAGE)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DataSourceOut:
    record = get_source(source_id, ctx, db)
    try:
        service.update_record(db, settings, record, body)
        record_event(
            db,
            action="datasource.update",
            actor_user_id=ctx.user.id,
            actor_subject=ctx.user.subject,
            workspace_id=ctx.workspace.id,
            target_type="data_source",
            target_id=str(record.id),
            request_id=ctx.request_id,
            details={"name": record.name, "fields": sorted(body.model_fields_set)},
        )
        db.commit()
        service.source_engines.remove(record.id)
        return service.source_out(settings, record)
    except service.HostNotAllowed as exc:
        db.rollback()
        raise _error(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    except SecretKeyError as exc:
        db.rollback()
        raise _error(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except IntegrityError as exc:
        db.rollback()
        raise _error(status.HTTP_409_CONFLICT, "Data-source name already exists") from exc


@router.post("/{source_id}/test", response_model=TestResult)
def test_source(
    source_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_permission(Permission.DATASOURCE_MANAGE)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TestResult:
    record = get_source(source_id, ctx, db)
    try:
        ok, latency, error = service.test_connection(settings, record)
    except (service.DataSourceError, SecretKeyError) as exc:
        raise _error(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    record.last_tested_at = datetime.now(UTC)
    record.last_test_ok = ok
    record.last_test_error = error
    record_event(
        db,
        action="datasource.test",
        outcome="success" if ok else "failure",
        actor_user_id=ctx.user.id,
        actor_subject=ctx.user.subject,
        workspace_id=ctx.workspace.id,
        target_type="data_source",
        target_id=str(record.id),
        request_id=ctx.request_id,
        details={"name": record.name, "ok": ok, "error": error},
    )
    db.commit()
    return TestResult(ok=ok, latency_ms=latency, error=error)


@router.get("/{source_id}/catalog", response_model=DataSourceCatalog)
def source_catalog(
    source_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_permission(Permission.SEMANTIC_MANAGE)),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> DataSourceCatalog:
    record = get_source(source_id, ctx, db)
    try:
        return service.read_catalog(settings, record)
    except (service.DataSourceError, SecretKeyError) as exc:
        raise _error(status.HTTP_502_BAD_GATEWAY, "Unable to read data-source metadata") from exc


@router.delete("/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_source(
    source_id: uuid.UUID,
    ctx: WorkspaceContext = Depends(require_workspace_permission(Permission.DATASOURCE_MANAGE)),
    db: Session = Depends(get_db),
) -> Response:
    record = get_source(source_id, ctx, db)
    dataset_count = db.execute(
        select(func.count())
        .select_from(SemanticDataset)
        .where(SemanticDataset.data_source_id == record.id)
    ).scalar_one()
    if dataset_count:
        raise _error(
            status.HTTP_409_CONFLICT, "Delete or reassign this source's semantic datasets first"
        )
    record_event(
        db,
        action="datasource.delete",
        actor_user_id=ctx.user.id,
        actor_subject=ctx.user.subject,
        workspace_id=ctx.workspace.id,
        target_type="data_source",
        target_id=str(record.id),
        request_id=ctx.request_id,
        details={"name": record.name, "engine": record.engine},
    )
    db.delete(record)
    db.commit()
    service.source_engines.remove(record.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
