from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND.parent
DEPS = PROJECT_ROOT / ".codex_deps" / "python"
if str(DEPS) not in sys.path:
    sys.path.insert(0, str(DEPS))
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

import uvicorn  # noqa: E402


if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=8080, reload=False)
