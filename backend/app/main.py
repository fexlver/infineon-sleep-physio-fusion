from __future__ import annotations

import json
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request as UrlRequest, urlopen

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import alignment, annotations, audio_ingest, audio_service_client, auth, cleaning, config, db, device_link, device_status, event_detail, heart_rate_import, storage
from .radar_service import radar_manager


class SubjectPayload(BaseModel):
    subject_id: str | None = None
    name: str = ""
    gender: str = ""
    age: int | None = None
    height_cm: float | None = None
    weight_kg: float | None = None
    notes: str = ""
    extra: dict[str, Any] = Field(default_factory=dict)


class SessionPayload(BaseModel):
    session_id: str | None = None
    subject_id: str = ""
    title: str = ""
    scenario: str = ""
    radar_position: str = ""
    audio_position: str = ""
    notes: str = ""


class DeviceHeartbeatPayload(BaseModel):
    node_id: str
    device_type: str
    firmware_version: str = ""
    uptime_ms: int | None = None
    wifi_rssi: int | None = None
    target_host: str = ""
    target_port: int | None = None
    last_error: str = ""


class BoardSetupPayload(BaseModel):
    setup_url: str = "http://192.168.4.1"


class BoardProvisionPayload(BoardSetupPayload):
    wifi_ssid: str = ""
    wifi_password: str = ""
    backend_host: str = ""
    backend_port: int = 8080
    audio_service_port: int = 8081
    radar_udp_port: int = 9988


class DeviceLinkTestPayload(BoardSetupPayload):
    wait_seconds: float = Field(default=8.0, ge=1.0, le=30.0)
    trigger_setup: bool = True


class CleaningRunPayload(BaseModel):
    session_id: str
    mode: str = "fast"


class AudioSegmentPayload(BaseModel):
    start_s: float
    end_s: float
    label: str = "snore"


class AnnotationPayload(BaseModel):
    event_label: str
    audio_quality: str
    radar_quality: str
    radar_observation: str
    heart_rate_quality: str
    heart_rate_response: str
    fusion_grade: str
    audio_segments: list[AudioSegmentPayload] = Field(default_factory=list)
    note: str = ""
    annotator: str = "管理员"


class AuthRegisterPayload(BaseModel):
    username: str
    password: str
    display_name: str = ""


class AuthLoginPayload(BaseModel):
    username: str
    password: str


app = FastAPI(title="Sleep Monitor Backend", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _model_data(payload: BaseModel) -> dict[str, Any]:
    if hasattr(payload, "model_dump"):
        return payload.model_dump()
    return payload.dict()


def _current_user_from_request(request: Request) -> dict[str, Any]:
    token = auth.parse_bearer_token(request.headers.get("Authorization"))
    user = auth.authenticate_token(token)
    if user is None:
        raise HTTPException(status_code=401, detail="not_authenticated")
    return user


def _audio_status_for_capture(active: dict[str, Any] | None) -> dict[str, Any]:
    """合并音频服务运行状态和 session 落盘统计。"""
    status = audio_service_client.status()
    if not active:
        return status

    session_id = str(active["session_id"])
    file_stats = storage.collect_session_audio_stats(session_id)
    # 采集控制页展示的是“当前批次已经落盘的数据”，不能只依赖音频服务进程内存计数。
    # 音频服务重启后 accepted_count 会归零，但 session/events 里的落盘数据仍然有效。
    return {**status, **file_stats}


def _first_header_value(value: str | None) -> str:
    """反向代理可能把多个值用逗号拼接，这里只取最靠近客户端的一项。"""
    return (value or "").split(",", 1)[0].strip()


def _request_origin(request: Request) -> tuple[str | None, int | None]:
    """提取浏览器访问后端时使用的 Host/端口，供板端配网默认值使用。"""
    forwarded_host = _first_header_value(request.headers.get("x-forwarded-host"))
    host_header = forwarded_host or _first_header_value(request.headers.get("host"))
    parsed_host = urlparse(f"//{host_header}") if host_header else None
    request_host = (parsed_host.hostname if parsed_host else None) or (request.url.hostname if request.url else None)

    forwarded_port = _first_header_value(request.headers.get("x-forwarded-port"))
    if forwarded_port.isdigit():
        return request_host, int(forwarded_port)
    if parsed_host and parsed_host.port:
        return request_host, parsed_host.port
    return request_host, request.url.port if request.url else None


def _board_setup_request(
    setup_url: str,
    path: str,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """通过后端转发板端配置请求，避免浏览器直接访问 SoftAP 时遇到 CORS 问题。"""
    base_url = setup_url.rstrip("/")
    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise HTTPException(status_code=400, detail="invalid_setup_url")

    body = None
    headers = {}
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = UrlRequest(f"{base_url}{path}", data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=5) as response:
            text = response.read(4096).decode("utf-8", errors="replace")
            try:
                response_body: Any = json.loads(text) if text else {}
            except json.JSONDecodeError:
                response_body = {"raw": text}
            return {"ok": True, "status_code": response.status, "body": response_body}
    except HTTPError as exc:
        text = exc.read(4096).decode("utf-8", errors="replace")
        raise HTTPException(status_code=502, detail=f"board_http_{exc.code}: {text}") from exc
    except URLError as exc:
        raise HTTPException(status_code=502, detail=f"board_unreachable: {exc.reason}") from exc
    except TimeoutError as exc:
        raise HTTPException(status_code=504, detail="board_request_timeout") from exc


@app.on_event("startup")
def startup() -> None:
    storage.ensure_data_dirs()
    db.init_db()


@app.get("/api/health")
def health() -> dict[str, Any]:
    return {"ok": True, "service": "sleep-monitor-backend", "data_root": config.DATA_ROOT.as_posix()}


@app.post("/api/auth/register")
def register_user(payload: AuthRegisterPayload) -> dict[str, Any]:
    try:
        session = auth.register_user(payload.username, payload.password, payload.display_name)
        return {"ok": True, **session}
    except auth.DuplicateUserError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/auth/login")
def login_user(payload: AuthLoginPayload) -> dict[str, Any]:
    try:
        session = auth.login_user(payload.username, payload.password)
        return {"ok": True, **session}
    except auth.InvalidCredentialsError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/auth/me")
def current_user(request: Request) -> dict[str, Any]:
    return {"ok": True, "user": _current_user_from_request(request)}


@app.post("/api/auth/logout")
def logout_user(request: Request) -> dict[str, Any]:
    token = auth.parse_bearer_token(request.headers.get("Authorization"))
    if auth.authenticate_token(token) is None:
        raise HTTPException(status_code=401, detail="not_authenticated")
    auth.logout_token(token)
    return {"ok": True}


@app.post("/api/subjects")
def create_subject(payload: SubjectPayload) -> dict[str, Any]:
    return storage.create_subject(_model_data(payload))


@app.get("/api/subjects")
def list_subjects() -> list[dict[str, Any]]:
    return storage.list_subjects()


@app.delete("/api/subjects/{subject_id}")
def delete_subject(subject_id: str) -> dict[str, Any]:
    try:
        subject = storage.delete_subject(subject_id)
        return {"ok": True, "subject": subject}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/sessions")
def create_session(payload: SessionPayload) -> dict[str, Any]:
    try:
        return storage.create_session(_model_data(payload))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/sessions")
def list_sessions(compact: bool = False) -> list[dict[str, Any]]:
    return storage.list_sessions(compact=compact)


@app.get("/api/sessions/active")
def active_session() -> dict[str, Any]:
    active = storage.get_active_session()
    return {"active": active is not None, "data": active}


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str) -> dict[str, Any]:
    session = storage.get_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="session_not_found")
    return session


@app.delete("/api/sessions/{session_id}")
def delete_session(session_id: str) -> dict[str, Any]:
    active = storage.get_active_session()
    if active and active.get("session_id") == session_id:
        raise HTTPException(status_code=409, detail="cannot_delete_active_session")
    try:
        session = storage.delete_session(session_id)
        return {"ok": True, "session": session}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/sessions/{session_id}/start")
def start_session(session_id: str) -> dict[str, Any]:
    try:
        session = storage.get_session(session_id)
        if session is None:
            raise FileNotFoundError(f"session not found: {session_id}")
        audio_status = audio_service_client.start(session_id)
        if not audio_status.get("running") or not audio_status.get("enabled"):
            raise RuntimeError(f"audio service not ready: {audio_status.get('last_error') or audio_status}")
        radar_status = radar_manager.start(session_id)
        if not radar_status.get("running") or radar_status.get("session_id") != session_id:
            audio_service_client.stop()
            raise RuntimeError(f"radar service not ready: {radar_status.get('last_error') or radar_status}")
        session = storage.set_active_session(session_id)
        return {"ok": True, "session": session, "audio": audio_status, "radar": radar_status}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        audio_service_client.stop()
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/sessions/{session_id}/stop")
def stop_session(session_id: str) -> dict[str, Any]:
    try:
        radar_status = radar_manager.stop()
        audio_status = audio_service_client.stop()
        session = storage.clear_active_session(session_id)
        return {"ok": True, "session": session, "audio": audio_status, "radar": radar_status}
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/audio/events")
async def upload_audio_event(request: Request) -> dict[str, Any]:
    query = {key: value for key, value in request.query_params.items()}
    source_ip = request.client.host if request.client else None
    source_port = request.client.port if request.client else None
    try:
        body = await request.body()
        return audio_ingest.save_audio_event(query, body, source_ip=source_ip, source_port=source_port)
    except RuntimeError as exc:
        device_status.record_error(
            query.get("node_id", "node_audio_e84"),
            "audio",
            str(exc),
            source_ip=source_ip,
            source_port=source_port,
        )
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        device_status.record_error(
            query.get("node_id", "node_audio_e84"),
            "audio",
            str(exc),
            source_ip=source_ip,
            source_port=source_port,
        )
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/sessions/{session_id}/events")
def list_events(
    session_id: str,
    offset: int | None = Query(default=None, ge=0),
    limit: int | None = Query(default=None, ge=1, le=200),
    search: str = "",
) -> list[dict[str, Any]] | dict[str, Any]:
    if storage.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session_not_found")
    # 没有分页参数时维持旧接口行为，避免影响采集控制页等已有调用方。
    if offset is not None or limit is not None or search:
        return storage.list_session_events_page(
            session_id,
            offset=offset or 0,
            limit=limit or 50,
            search=search,
        )
    return storage.list_session_events(session_id)


@app.get("/api/sessions/{session_id}/events/{event_id}")
def get_session_event_detail(session_id: str, event_id: str) -> dict[str, Any]:
    try:
        return event_detail.build_event_detail(session_id, event_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/sessions/{session_id}/events/{event_id}/audio.wav")
def get_session_event_audio(session_id: str, event_id: str) -> FileResponse:
    try:
        wav_path = event_detail.audio_wav_path(session_id, event_id)
        return FileResponse(wav_path, media_type="audio/wav", filename=f"{event_id}.wav")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/sessions/{session_id}/events/{event_id}/visualization")
def get_session_event_visualization(
    session_id: str,
    event_id: str,
    max_points: int = event_detail.DEFAULT_MAX_POINTS,
) -> dict[str, Any]:
    try:
        return event_detail.build_event_visualization(session_id, event_id, max_points=max_points)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/events/{event_id}")
def get_event(event_id: str) -> dict[str, Any]:
    found = storage.find_event_dir(event_id)
    if found is None:
        raise HTTPException(status_code=404, detail="event_not_found")
    event_dir, session_id = found
    return storage.read_event_summary(event_dir, session_id)


@app.get("/api/services/status")
def services_status() -> dict[str, Any]:
    return {
        "fastapi": {"running": True, "host": "0.0.0.0", "port": 8080},
        "audio": audio_service_client.status(),
        "radar": radar_manager.status(),
        "devices": device_status.all_status(),
        "active_session": storage.get_active_session(),
        "data_root": config.DATA_ROOT.as_posix(),
    }


@app.get("/api/capture/status")
def capture_status() -> dict[str, Any]:
    active = storage.get_active_session()
    active_session_payload = active
    elapsed_seconds = None
    if active:
        session = active.get("session") or {}
        elapsed_seconds = storage.session_capture_elapsed_seconds(session, active)
        active_session_payload = {
            **active,
            "session": {
                **session,
                "capture_duration_seconds": elapsed_seconds,
            },
        }
    return {
        "fastapi": {"running": True, "host": "0.0.0.0", "port": 8080},
        "active": active is not None,
        "active_session": active_session_payload,
        "elapsed_seconds": elapsed_seconds,
        "audio": _audio_status_for_capture(active),
        "radar": radar_manager.status(),
        "devices": device_status.all_status(),
        "data_root": config.DATA_ROOT.as_posix(),
    }


@app.post("/api/services/radar/start")
def start_radar() -> dict[str, Any]:
    try:
        return radar_manager.start()
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.post("/api/services/radar/stop")
def stop_radar() -> dict[str, Any]:
    return radar_manager.stop()


@app.post("/api/sessions/{session_id}/align")
def align_session(session_id: str) -> dict[str, Any]:
    if storage.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session_not_found")
    return alignment.align_session(session_id)


@app.post("/api/sessions/{session_id}/heart-rate/import")
async def import_session_heart_rate(session_id: str, request: Request) -> dict[str, Any]:
    if storage.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session_not_found")
    try:
        return heart_rate_import.import_heart_rate_multipart(
            session_id,
            request.headers.get("content-type", ""),
            await request.body(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/events/{event_id}/alignment")
def get_alignment(event_id: str) -> dict[str, Any]:
    found = storage.find_event_dir(event_id)
    if found is None:
        raise HTTPException(status_code=404, detail="event_not_found")
    event_dir, _session_id = found
    payload = storage.read_json(event_dir / "alignment.json")
    if payload is None:
        raise HTTPException(status_code=404, detail="alignment_not_found")
    return payload


@app.post("/api/sessions/{session_id}/cleaning-runs")
def create_session_cleaning_run(
    session_id: str,
    background_tasks: BackgroundTasks,
    payload: CleaningRunPayload | None = None,
) -> dict[str, Any]:
    if storage.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session_not_found")
    mode = payload.mode if payload is not None else "fast"
    run = cleaning.start_cleaning_run(session_id, mode=mode)
    background_tasks.add_task(cleaning.run_cleaning_job, session_id, run["run"]["run_id"])
    return run


@app.get("/api/sessions/{session_id}/cleaning-runs/latest")
def get_latest_cleaning_run(session_id: str) -> dict[str, Any]:
    if storage.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session_not_found")
    return cleaning.latest_cleaning_run(session_id)


@app.get("/api/sessions/{session_id}/cleaning-runs/latest/status")
def get_latest_cleaning_status(session_id: str) -> dict[str, Any]:
    if storage.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session_not_found")
    return cleaning.latest_cleaning_status(session_id)


@app.get("/api/sessions/{session_id}/cleaning-runs/latest/queue")
def get_latest_cleaning_queue(
    session_id: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    suggestion: str = "all",
    search: str = "",
) -> dict[str, Any]:
    if storage.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session_not_found")
    return cleaning.latest_cleaning_queue_page(
        session_id,
        offset=offset,
        limit=limit,
        suggestion=suggestion,
        search=search,
    )


@app.get("/api/annotation-schema")
def get_annotation_schema() -> dict[str, Any]:
    return annotations.annotation_schema()


@app.get("/api/sessions/{session_id}/annotation-queue")
def get_annotation_queue(
    session_id: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    filter: str = "all",
    search: str = "",
    resync: bool = False,
) -> dict[str, Any]:
    if storage.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session_not_found")
    return annotations.annotation_queue_page(
        session_id,
        offset=offset,
        limit=limit,
        queue_filter=filter,
        search=search,
        force_event_sync=resync,
    )


@app.get("/api/sessions/{session_id}/events/{event_id}/annotation")
def get_event_annotation(session_id: str, event_id: str) -> dict[str, Any]:
    try:
        return annotations.get_annotation(session_id, event_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.put("/api/sessions/{session_id}/events/{event_id}/annotation")
def save_event_annotation(session_id: str, event_id: str, payload: AnnotationPayload) -> dict[str, Any]:
    try:
        return {
            "ok": True,
            "annotation": annotations.save_annotation(session_id, event_id, _model_data(payload)),
        }
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/sessions/{session_id}/annotations/export")
def export_session_annotations(session_id: str) -> PlainTextResponse:
    if storage.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session_not_found")
    return PlainTextResponse(
        annotations.export_annotations(session_id),
        media_type="application/x-ndjson; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{session_id}_annotations.jsonl"'},
    )


@app.get("/api/sessions/{session_id}/annotations/export-package")
def export_session_labeled_dataset(session_id: str) -> StreamingResponse:
    if storage.get_session(session_id) is None:
        raise HTTPException(status_code=404, detail="session_not_found")
    archive = annotations.export_labeled_dataset_zip(session_id)
    return StreamingResponse(
        archive,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{session_id}_labeled_events.zip"'},
    )


@app.post("/api/processing/snore-cleaning-runs")
def create_cleaning_run() -> dict[str, Any]:
    return {"ok": False, "status": "placeholder", "message": "模型清洗逻辑待接入"}


@app.post("/api/annotations")
def create_annotation() -> dict[str, Any]:
    return {"ok": False, "status": "placeholder", "message": "人工标注保存逻辑待接入"}


@app.get("/api/devices")
def list_devices() -> list[dict[str, Any]]:
    return [
        {"node_id": node_id, "name": item["name"], "device_type": item["device_type"], "config_source": "firmware"}
        for node_id, item in device_link.DEVICE_CONFIGS.items()
    ]


@app.post("/api/devices/heartbeat")
def receive_device_heartbeat(payload: DeviceHeartbeatPayload, request: Request) -> dict[str, Any]:
    source_ip = request.client.host if request.client else None
    source_port = request.client.port if request.client else None
    device = device_status.record_heartbeat(_model_data(payload), source_ip=source_ip, source_port=source_port)
    return {"ok": True, "device": device}


@app.get("/api/devices/status")
def devices_status() -> dict[str, Any]:
    return device_status.all_status()


@app.get("/api/network/interfaces")
def network_interfaces() -> dict[str, Any]:
    return {"interfaces": device_status.list_network_interfaces()}


@app.get("/api/system/network-profile")
def system_network_profile(request: Request) -> dict[str, Any]:
    request_host, request_port = _request_origin(request)
    return device_link.build_network_profile(request_host=request_host, request_port=request_port)


@app.post("/api/devices/{node_id}/setup/status")
def device_setup_status(node_id: str, payload: BoardSetupPayload) -> dict[str, Any]:
    try:
        device_link.device_config(node_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    result = _board_setup_request(payload.setup_url, "/status")
    return {"ok": True, "node_id": node_id, "setup": result}


@app.post("/api/devices/{node_id}/provision")
def provision_device(node_id: str, payload: BoardProvisionPayload) -> dict[str, Any]:
    try:
        device_link.device_config(node_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    data = _model_data(payload)
    setup_url = str(data.pop("setup_url"))
    result = _board_setup_request(setup_url, "/config", method="POST", payload={**data, "node_id": node_id})
    return {"ok": True, "node_id": node_id, "setup": result}


@app.post("/api/devices/{node_id}/link-test")
def device_link_test(node_id: str, payload: DeviceLinkTestPayload) -> dict[str, Any]:
    try:
        node_id = device_link.normalize_node_id(node_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    def trigger() -> dict[str, Any]:
        if not payload.trigger_setup:
            return {"ok": True, "skipped": True}
        return _board_setup_request(payload.setup_url, "/test-heartbeat", method="POST")

    if node_id == "node_radar_001":
        return device_link.run_radar_link_test(payload.wait_seconds, trigger)
    return device_link.run_audio_link_test(node_id, payload.wait_seconds, trigger)


@app.post("/api/devices/setup/status")
def board_setup_status(payload: BoardSetupPayload) -> dict[str, Any]:
    return _board_setup_request(payload.setup_url, "/status")


@app.post("/api/devices/setup/test-heartbeat")
def board_setup_test_heartbeat(payload: BoardSetupPayload) -> dict[str, Any]:
    return _board_setup_request(payload.setup_url, "/test-heartbeat", method="POST")


@app.post("/api/devices/provision")
def provision_board(payload: BoardProvisionPayload) -> dict[str, Any]:
    data = _model_data(payload)
    setup_url = str(data.pop("setup_url"))
    return _board_setup_request(setup_url, "/config", method="POST", payload=data)
