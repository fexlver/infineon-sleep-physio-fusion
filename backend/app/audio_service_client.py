from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any

from . import config


def _request_json(path: str, method: str = "GET", payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """调用独立音频服务，失败时返回结构化状态，避免主后端直接崩溃。"""
    data = None
    headers = {"Content-Type": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(
        f"{config.AUDIO_SERVICE_BASE_URL}{path}",
        data=data,
        headers=headers,
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=1.5) as response:
            body = response.read().decode("utf-8")
            return json.loads(body) if body else {}
    except (OSError, urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError) as exc:
        return {
            "running": False,
            "enabled": False,
            "host": config.AUDIO_SERVICE_HOST,
            "port": config.AUDIO_SERVICE_PORT,
            "last_error": str(exc),
        }


def start(session_id: str) -> dict[str, Any]:
    return _request_json("/control/start", method="POST", payload={"session_id": session_id})


def stop() -> dict[str, Any]:
    return _request_json("/control/stop", method="POST", payload={})


def status() -> dict[str, Any]:
    return _request_json("/status")
