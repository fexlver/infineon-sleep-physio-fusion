from __future__ import annotations

import threading
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from app import audio_ingest, config, device_status, storage


class ControlPayload(BaseModel):
    session_id: str | None = None


class AudioServiceState:
    """记录音频服务的逻辑激活状态和运行统计。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.started_at = storage.now_iso()
        self.enabled = False
        self.session_id: str | None = None
        self.accepted_count = 0
        self.rejected_count = 0
        self.total_audio_bytes = 0
        self.last_audio_at: str | None = None
        self.last_event_dir: str | None = None
        self.last_error: str | None = None

    def start(self, session_id: str) -> dict[str, Any]:
        with self._lock:
            self.enabled = True
            self.session_id = session_id
            self.accepted_count = 0
            self.rejected_count = 0
            self.total_audio_bytes = 0
            self.last_audio_at = None
            self.last_event_dir = None
            self.last_error = None
            return self.status()

    def stop(self) -> dict[str, Any]:
        with self._lock:
            self.enabled = False
            self.session_id = None
            return self.status()

    def mark_rejected(self, error: str) -> None:
        with self._lock:
            self.rejected_count += 1
            self.last_error = error

    def mark_accepted(self, result: dict[str, Any]) -> None:
        with self._lock:
            self.accepted_count += 1
            self.total_audio_bytes += int(result.get("bytes") or 0)
            self.last_audio_at = storage.now_iso()
            self.last_event_dir = result.get("event_dir")
            self.last_error = None

    def current_session_id(self) -> str | None:
        with self._lock:
            return self.session_id if self.enabled else None

    def status(self) -> dict[str, Any]:
        return {
            "running": True,
            "enabled": self.enabled,
            "host": config.AUDIO_SERVICE_HOST,
            "port": config.AUDIO_SERVICE_PORT,
            "started_at": self.started_at,
            "session_id": self.session_id,
            "accepted_count": self.accepted_count,
            "rejected_count": self.rejected_count,
            "total_audio_bytes": self.total_audio_bytes,
            "last_audio_at": self.last_audio_at,
            "last_event_dir": self.last_event_dir,
            "last_error": self.last_error,
        }


app = FastAPI(title="Sleep Monitor Audio Service", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
state = AudioServiceState()


@app.on_event("startup")
def startup() -> None:
    storage.ensure_data_dirs()


@app.get("/status")
def status() -> dict[str, Any]:
    return state.status()


@app.post("/control/start")
def control_start(payload: ControlPayload) -> dict[str, Any]:
    if not payload.session_id:
        raise HTTPException(status_code=400, detail="session_id_required")
    if storage.get_session(payload.session_id) is None:
        raise HTTPException(status_code=404, detail="session_not_found")
    return state.start(payload.session_id)


@app.post("/control/stop")
def control_stop() -> dict[str, Any]:
    return state.stop()


@app.post("/audio/events")
async def upload_audio_event(request: Request) -> dict[str, Any]:
    query = {key: value for key, value in request.query_params.items()}
    source_ip = request.client.host if request.client else None
    source_port = request.client.port if request.client else None
    session_id = state.current_session_id()
    if session_id is None:
        state.mark_rejected("audio service is disabled")
        device_status.record_error(
            query.get("node_id", "node_audio_e84"),
            "audio",
            "audio service is disabled",
            source_ip=source_ip,
            source_port=source_port,
        )
        raise HTTPException(status_code=409, detail="audio_service_disabled")

    try:
        body = await request.body()
        result = audio_ingest.save_audio_event(
            query,
            body,
            session_id=session_id,
            source_ip=source_ip,
            source_port=source_port,
        )
        state.mark_accepted(result)
        return result
    except RuntimeError as exc:
        state.mark_rejected(str(exc))
        device_status.record_error(
            query.get("node_id", "node_audio_e84"),
            "audio",
            str(exc),
            source_ip=source_ip,
            source_port=source_port,
        )
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        state.mark_rejected(str(exc))
        device_status.record_error(
            query.get("node_id", "node_audio_e84"),
            "audio",
            str(exc),
            source_ip=source_ip,
            source_port=source_port,
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc
