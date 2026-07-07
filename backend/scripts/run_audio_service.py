from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND = PROJECT_ROOT / "backend"
AUDIO_SERVICE = PROJECT_ROOT / "audio" / "cloud_audio_service"
DEPS = PROJECT_ROOT / ".codex_deps" / "python"
if str(DEPS) not in sys.path:
    sys.path.insert(0, str(DEPS))
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))
if str(AUDIO_SERVICE) not in sys.path:
    sys.path.insert(0, str(AUDIO_SERVICE))

import uvicorn  # noqa: E402

from app import config  # noqa: E402


if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=config.AUDIO_SERVICE_PORT,
        reload=False,
    )
