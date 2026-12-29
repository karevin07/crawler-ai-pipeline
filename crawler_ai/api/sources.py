from fastapi import APIRouter, Depends, HTTPException
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from crawler_ai.api.auth import require_auth
from crawler_ai.db import get_session
from crawler_ai.models import Source
from crawler_ai.schemas import SourceResponse, SourceUpsertRequest
from crawler_ai.services import registry

router = APIRouter(prefix="/sources", tags=["sources"], dependencies=[Depends(require_auth)])


def _source_response(source: Source) -> SourceResponse:
    return SourceResponse(
        id=source.id,
        name=source.name,
        category=source.category,
        discovery_url=source.discovery_url,
        enabled=source.enabled,
        config=source.config,
        created_at=source.created_at,
        updated_at=source.updated_at,
    )


@router.get("", response_model=list[SourceResponse])
async def list_sources(session: AsyncSession = Depends(get_session)):
    sources = await registry.list_sources(session)
    return [_source_response(source) for source in sources]


@router.post("", response_model=SourceResponse)
async def upsert_source(request: SourceUpsertRequest, session: AsyncSession = Depends(get_session)):
    # config is a free-form dict, but the keys SourceOverrides claims must be usable.
    # Rejecting here beats storing a value that is silently ignored at crawl time.
    try:
        registry.validate_source_type(request.config)
        registry.SourceOverrides.model_validate(request.config or {})
    except (ValidationError, registry.SourceConfigError) as exc:
        raise HTTPException(status_code=422, detail=f"invalid source config: {exc}") from exc

    source = await registry.upsert_source(
        session,
        source_id=request.id,
        name=request.name,
        discovery_url=request.discovery_url,
        category=request.category,
        enabled=request.enabled,
        config=request.config,
    )
    return _source_response(source)
