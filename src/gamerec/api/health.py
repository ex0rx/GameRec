# src/gamerec/api/health.py

import asyncio
import logging

import httpx
from fastapi import APIRouter
from fastapi.responses import JSONResponse
from qdrant_client.http.exceptions import ApiException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from gamerec.db import SessionLocal
from gamerec.integrations.qdrant import get_qdrant_client
from gamerec.services.vector_store import validate_game_collection

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready() -> JSONResponse:
    try:
        async with asyncio.timeout(8):
            async with SessionLocal() as db:
                await db.execute(text("SELECT 1"))
            client = get_qdrant_client()
            try:
                await validate_game_collection(client)
            finally:
                await client.close()
    except (ApiException, httpx.HTTPError, SQLAlchemyError, OSError, ValueError) as exc:
        logging.getLogger(__name__).warning("Readiness failed (%s)", type(exc).__name__)
        return JSONResponse(
            {"status": "unavailable"},
            status_code=503,
            headers={"Cache-Control": "no-store"},
        )
    return JSONResponse({"status": "ok"}, headers={"Cache-Control": "no-store"})
