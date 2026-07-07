from __future__ import annotations

import shutil
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND = PROJECT_ROOT / "backend"
DEPS = PROJECT_ROOT / ".codex_deps" / "python"
if str(DEPS) not in sys.path:
    sys.path.insert(0, str(DEPS))
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app import config, storage  # noqa: E402


def migrate(apply: bool = False) -> None:
    """把旧的 data/sessions/<session_id> 迁移到人员目录。

    默认只打印计划，传入 --apply 后才实际移动目录。
    """
    storage.ensure_data_dirs()
    legacy_root_base = config.SESSIONS_DIR.resolve()
    subject_root_base = config.SUBJECTS_DIR.resolve()

    for meta_path in sorted(config.SESSIONS_DIR.glob("*/session.json")):
        legacy_root = meta_path.parent
        session = storage.read_json(meta_path, {})
        session_id = str(session.get("session_id") or legacy_root.name)
        subject_id = storage.safe_name(str(session.get("subject_id") or ""), "")
        if not subject_id:
            print(f"SKIP no subject_id: {legacy_root}")
            continue
        if not (storage.subject_dir(subject_id) / "profile.json").exists():
            print(f"SKIP missing subject profile {subject_id}: {legacy_root}")
            continue

        target = storage.subject_sessions_dir(subject_id) / legacy_root.name
        resolved_source = legacy_root.resolve()
        resolved_target = target.resolve()
        if legacy_root_base not in (resolved_source, *resolved_source.parents):
            print(f"SKIP unsafe source: {legacy_root}")
            continue
        if subject_root_base not in (resolved_target, *resolved_target.parents):
            print(f"SKIP unsafe target: {target}")
            continue
        if target.exists():
            print(f"SKIP target exists: {target}")
            continue

        print(f"{'MOVE' if apply else 'PLAN'} {legacy_root} -> {target}")
        if apply:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(legacy_root), str(target))

    if apply and config.SESSIONS_DIR.exists():
        try:
            config.SESSIONS_DIR.rmdir()
            print(f"REMOVE empty legacy root: {config.SESSIONS_DIR}")
        except OSError:
            print(f"KEEP non-empty legacy root: {config.SESSIONS_DIR}")


if __name__ == "__main__":
    migrate(apply="--apply" in sys.argv)
