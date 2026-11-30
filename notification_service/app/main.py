"""HTTP API уведомлений."""

import os
import sqlite3
from pathlib import Path
from typing import Literal
from uuid import UUID

from fastapi import FastAPI, HTTPException, Response
from pydantic import BaseModel, Field

from .monitor import install
from .storage import MessageConflict, NotificationStorage


class NotificationRequest(BaseModel):
    message_id: UUID
    text: str = Field(min_length=1, max_length=10_000)
    recipient: str | None = Field(default=None, min_length=1, max_length=300)


class NotificationResponse(BaseModel):
    status: Literal["created", "duplicate"]
    filename: str


def create_app(data_dir: Path) -> FastAPI:
    service = FastAPI(title="Iris Notification Service")
    install(service, "notification")
    storage = NotificationStorage(data_dir, service.state.files_created.inc)

    @service.get("/health")
    def health():
        return {"status": "ok"}

    @service.get("/ready")
    def ready():
        if not storage.is_ready():
            raise HTTPException(status_code=503, detail="storage_unavailable")
        return {"status": "ready"}

    @service.post(
        "/notifications",
        response_model=NotificationResponse,
        status_code=201,
        responses={
            200: {"model": NotificationResponse, "description": "Повтор того же запроса"},
            409: {"description": "У идентификатора уже есть другое содержимое"},
        },
    )
    def post_notification(request: NotificationRequest, response: Response):
        if storage.unavailable:
            raise HTTPException(status_code=503, detail="storage_unavailable")
        try:
            created, filename = storage.save(request.message_id, request.text, request.recipient)
        except MessageConflict as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except (OSError, sqlite3.Error) as exc:
            raise HTTPException(status_code=503, detail="storage_unavailable") from exc
        response.status_code = 201 if created else 200
        return NotificationResponse(
            status="created" if created else "duplicate",
            filename=filename,
        )

    return service


default_dir = Path(__file__).resolve().parents[2] / "var"
app = create_app(Path(os.getenv("NOTIFICATIONS_DATA_DIR") or default_dir))
