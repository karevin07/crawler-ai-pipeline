from fastapi import APIRouter, Depends, Response
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from crawler_ai.db import get_session
from crawler_ai.schemas import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health(response: Response, session: AsyncSession = Depends(get_session)):
    try:
        await session.execute(text("select 1"))
        database = "ok"
    except Exception:  # noqa: BLE001
        database = "unavailable"
        response.status_code = 503
    return HealthResponse(status="ok" if database == "ok" else "degraded", database=database)
