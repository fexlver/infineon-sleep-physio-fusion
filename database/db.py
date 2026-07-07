from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from . import config, storage


SUGGESTION_ORDER = {"keep": 0, "review": 1, "reject": 2, "invalid": 3, "pending": 4}
SUGGESTION_FILTERS = {"keep", "review", "reject", "invalid", "pending"}
QUEUE_FILTERS = {
    "all",
    *SUGGESTION_FILTERS,
    "unlabeled",
    "labeled",
    "needs_review",
    "high_quality",
    "radar_missing",
    "heart_rate_missing",
}


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    config.SQLITE_DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(config.SQLITE_DB_PATH)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def init_db() -> None:
    """初始化本地 SQLite。数据库只保存索引和标签，不保存 WAV/BIN/NPY 大文件。"""
    with connect() as connection:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS subjects (
                subject_id TEXT PRIMARY KEY,
                name TEXT,
                gender TEXT,
                age INTEGER,
                height_cm REAL,
                weight_kg REAL,
                notes TEXT,
                created_at TEXT
            );

            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                subject_id TEXT,
                title TEXT,
                scenario TEXT,
                status TEXT,
                started_at TEXT,
                stopped_at TEXT,
                capture_duration_seconds INTEGER DEFAULT 0,
                storage_path TEXT,
                created_at TEXT
            );

            CREATE TABLE IF NOT EXISTS users (
                user_id TEXT PRIMARY KEY,
                username TEXT NOT NULL UNIQUE,
                display_name TEXT,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'annotator',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_login_at TEXT
            );

            CREATE TABLE IF NOT EXISTS auth_tokens (
                token_hash TEXT PRIMARY KEY,
                user_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                revoked_at TEXT,
                FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS events (
                session_id TEXT NOT NULL,
                event_id TEXT NOT NULL,
                event_time TEXT,
                received_at_unix_ms INTEGER,
                audio_path TEXT,
                radar_path TEXT,
                heart_rate_path TEXT,
                has_audio INTEGER DEFAULT 0,
                has_radar INTEGER DEFAULT 0,
                has_heart_rate INTEGER DEFAULT 0,
                audio_bytes INTEGER,
                radar_frame_count INTEGER,
                created_at TEXT,
                PRIMARY KEY (session_id, event_id)
            );

            CREATE TABLE IF NOT EXISTS cleaning_results (
                session_id TEXT NOT NULL,
                event_id TEXT NOT NULL,
                run_id TEXT,
                suggestion TEXT NOT NULL DEFAULT 'pending',
                audio_label TEXT,
                snore_score REAL,
                board_confidence REAL,
                radar_quality TEXT,
                radar_frame_count INTEGER,
                radar_loss_ratio REAL,
                heart_rate_status TEXT,
                reason TEXT,
                payload_json TEXT,
                created_at TEXT,
                updated_at TEXT,
                PRIMARY KEY (session_id, event_id)
            );

            CREATE TABLE IF NOT EXISTS annotations (
                session_id TEXT NOT NULL,
                event_id TEXT NOT NULL,
                event_label TEXT NOT NULL,
                audio_quality TEXT NOT NULL,
                radar_quality TEXT NOT NULL,
                radar_observation TEXT NOT NULL,
                heart_rate_quality TEXT NOT NULL,
                heart_rate_response TEXT NOT NULL,
                fusion_grade TEXT NOT NULL,
                note TEXT,
                annotator TEXT,
                revision INTEGER NOT NULL DEFAULT 1,
                annotated_at TEXT,
                updated_at TEXT,
                payload_json TEXT,
                PRIMARY KEY (session_id, event_id)
            );

            CREATE TABLE IF NOT EXISTS annotation_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                event_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                annotator TEXT,
                revision INTEGER NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id);
            CREATE INDEX IF NOT EXISTS idx_cleaning_session_suggestion ON cleaning_results(session_id, suggestion);
            CREATE INDEX IF NOT EXISTS idx_cleaning_event ON cleaning_results(session_id, event_id);
            CREATE INDEX IF NOT EXISTS idx_annotations_session ON annotations(session_id);
            CREATE INDEX IF NOT EXISTS idx_annotations_fusion ON annotations(session_id, fusion_grade);
            CREATE INDEX IF NOT EXISTS idx_auth_tokens_user ON auth_tokens(user_id);
            """
        )


def create_user(user: dict[str, Any]) -> dict[str, Any]:
    init_db()
    now = storage.now_iso()
    payload = {
        "user_id": user.get("user_id"),
        "username": user.get("username"),
        "display_name": user.get("display_name") or user.get("username"),
        "password_hash": user.get("password_hash"),
        "role": user.get("role") or "annotator",
        "created_at": now,
        "updated_at": now,
    }
    try:
        with connect() as connection:
            connection.execute(
                """
                INSERT INTO users (
                    user_id, username, display_name, password_hash, role,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payload["user_id"],
                    payload["username"],
                    payload["display_name"],
                    payload["password_hash"],
                    payload["role"],
                    payload["created_at"],
                    payload["updated_at"],
                ),
            )
    except sqlite3.IntegrityError as exc:
        raise ValueError("username_already_exists") from exc
    return payload


def get_user_by_username(username: str) -> dict[str, Any] | None:
    init_db()
    with connect() as connection:
        row = connection.execute(
            "SELECT * FROM users WHERE username = ?",
            (username,),
        ).fetchone()
    return dict(row) if row else None


def get_user_by_id(user_id: str) -> dict[str, Any] | None:
    init_db()
    with connect() as connection:
        row = connection.execute(
            "SELECT * FROM users WHERE user_id = ?",
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def mark_user_login(user_id: str) -> None:
    init_db()
    now = storage.now_iso()
    with connect() as connection:
        connection.execute(
            "UPDATE users SET last_login_at = ?, updated_at = ? WHERE user_id = ?",
            (now, now, user_id),
        )


def create_auth_token(token_hash: str, user_id: str, expires_at: str) -> None:
    init_db()
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO auth_tokens (token_hash, user_id, created_at, expires_at, revoked_at)
            VALUES (?, ?, ?, ?, NULL)
            """,
            (token_hash, user_id, storage.now_iso(), expires_at),
        )


def get_auth_session(token_hash: str) -> dict[str, Any] | None:
    init_db()
    with connect() as connection:
        row = connection.execute(
            """
            SELECT
                t.token_hash,
                t.created_at AS token_created_at,
                t.expires_at,
                t.revoked_at,
                u.user_id,
                u.username,
                u.display_name,
                u.role,
                u.created_at,
                u.updated_at,
                u.last_login_at
            FROM auth_tokens t
            JOIN users u ON u.user_id = t.user_id
            WHERE t.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
    return dict(row) if row else None


def revoke_auth_token(token_hash: str) -> None:
    init_db()
    with connect() as connection:
        connection.execute(
            "UPDATE auth_tokens SET revoked_at = COALESCE(revoked_at, ?) WHERE token_hash = ?",
            (storage.now_iso(), token_hash),
        )


def _to_int(value: Any) -> int | None:
    try:
        if value in (None, ""):
            return None
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _to_float(value: Any) -> float | None:
    try:
        if value in (None, ""):
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _has_heart_rate_files(event_dir: Path) -> bool:
    heart_rate_dir = event_dir / "heart_rate"
    return heart_rate_dir.is_dir() and any(path.is_file() for path in heart_rate_dir.iterdir())


def upsert_subject(subject: dict[str, Any]) -> None:
    init_db()
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO subjects (subject_id, name, gender, age, height_cm, weight_kg, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(subject_id) DO UPDATE SET
                name=excluded.name,
                gender=excluded.gender,
                age=excluded.age,
                height_cm=excluded.height_cm,
                weight_kg=excluded.weight_kg,
                notes=excluded.notes,
                created_at=COALESCE(subjects.created_at, excluded.created_at)
            """,
            (
                subject.get("subject_id"),
                subject.get("name"),
                subject.get("gender"),
                subject.get("age"),
                subject.get("height_cm"),
                subject.get("weight_kg"),
                subject.get("notes"),
                subject.get("created_at"),
            ),
        )


UPSERT_SESSION_SQL = """
    INSERT INTO sessions (
        session_id, subject_id, title, scenario, status, started_at, stopped_at,
        capture_duration_seconds, storage_path, created_at
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(session_id) DO UPDATE SET
        subject_id=excluded.subject_id,
        title=excluded.title,
        scenario=excluded.scenario,
        status=excluded.status,
        started_at=excluded.started_at,
        stopped_at=excluded.stopped_at,
        capture_duration_seconds=excluded.capture_duration_seconds,
        storage_path=excluded.storage_path,
        created_at=COALESCE(sessions.created_at, excluded.created_at)
"""


UPSERT_EVENT_SQL = """
    INSERT INTO events (
        session_id, event_id, event_time, received_at_unix_ms, audio_path, radar_path,
        heart_rate_path, has_audio, has_radar, has_heart_rate, audio_bytes,
        radar_frame_count, created_at
    )
    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(session_id, event_id) DO UPDATE SET
        event_time=excluded.event_time,
        received_at_unix_ms=excluded.received_at_unix_ms,
        audio_path=excluded.audio_path,
        radar_path=excluded.radar_path,
        heart_rate_path=excluded.heart_rate_path,
        has_audio=excluded.has_audio,
        has_radar=excluded.has_radar,
        has_heart_rate=excluded.has_heart_rate,
        audio_bytes=excluded.audio_bytes,
        radar_frame_count=excluded.radar_frame_count
"""


def _session_values(session: dict[str, Any], storage_path: str | None = None) -> tuple[Any, ...]:
    return (
        session.get("session_id"),
        session.get("subject_id"),
        session.get("title"),
        session.get("scenario"),
        session.get("status"),
        session.get("started_at"),
        session.get("stopped_at"),
        _to_int(session.get("capture_duration_seconds")) or 0,
        storage_path,
        session.get("created_at"),
    )


def _event_values(
    session_id: str,
    event_dir: Path,
    summary: dict[str, Any],
    created_at: str,
) -> tuple[Any, ...]:
    files = summary.get("files") or {}
    has_audio = bool(files.get("audio_wav") or files.get("audio_meta"))
    has_radar = bool(files.get("radar_bin"))
    has_heart_rate = _has_heart_rate_files(event_dir)
    return (
        session_id,
        summary.get("event_id"),
        summary.get("event_id"),
        _to_int(summary.get("received_at_unix_ms")),
        (event_dir / "audio.wav").as_posix() if has_audio else None,
        (event_dir / "radar_frames.bin").as_posix() if has_radar else None,
        (event_dir / "heart_rate").as_posix() if (event_dir / "heart_rate").exists() else None,
        int(has_audio),
        int(has_radar),
        int(has_heart_rate),
        _to_int(summary.get("audio_bytes")),
        _to_int(summary.get("radar_frame_count")),
        created_at,
    )


def upsert_session(session: dict[str, Any], storage_path: str | None = None) -> None:
    init_db()
    with connect() as connection:
        connection.execute(UPSERT_SESSION_SQL, _session_values(session, storage_path))


def upsert_event(session_id: str, event_dir: Path, summary: dict[str, Any]) -> None:
    init_db()
    with connect() as connection:
        connection.execute(UPSERT_EVENT_SQL, _event_values(session_id, event_dir, summary, storage.now_iso()))


def sync_session_event(session_id: str, event_id: str, event_dir: Path | None = None) -> None:
    """只同步单个事件到 SQLite 索引，用于保存标注等高频交互路径。"""
    init_db()
    session = storage.get_session(session_id)
    if session is None:
        raise FileNotFoundError(f"session not found: {session_id}")
    root = storage.session_dir(session_id)
    event_dir = event_dir or (storage.session_events_dir(session_id) / storage.safe_name(event_id, "event"))
    if not event_dir.is_dir():
        raise FileNotFoundError(f"event not found: {event_id}")

    summary = storage.read_event_summary(event_dir, session_id=session_id, include_alignment_payload=False)
    now = storage.now_iso()
    with connect() as connection:
        connection.execute(UPSERT_SESSION_SQL, _session_values(session, root.as_posix()))
        connection.execute(UPSERT_EVENT_SQL, _event_values(session_id, event_dir, summary, now))


def sync_session_events(session_id: str) -> None:
    """把 session 事件目录同步到 SQLite 索引。

    标注页进入和筛选会频繁调用该函数，因此必须用单个事务批量写入，避免每个事件
    都打开一次 SQLite 连接造成明显首屏卡顿。
    """
    init_db()
    session = storage.get_session(session_id)
    if session is None:
        raise FileNotFoundError(f"session not found: {session_id}")
    root = storage.session_dir(session_id)
    events_root = storage.session_events_dir(session_id)
    event_values: list[tuple[Any, ...]] = []
    event_ids: set[str] = set()
    if events_root.exists():
        now = storage.now_iso()
        for event_dir in events_root.iterdir():
            if not event_dir.is_dir():
                continue
            summary = storage.read_event_summary(event_dir, session_id=session_id, include_alignment_payload=False)
            event_id = str(summary.get("event_id") or event_dir.name)
            event_ids.add(event_id)
            event_values.append(_event_values(session_id, event_dir, summary, now))

    with connect() as connection:
        connection.execute(UPSERT_SESSION_SQL, _session_values(session, root.as_posix()))
        if event_values:
            connection.executemany(UPSERT_EVENT_SQL, event_values)

        # 文件目录被删除后同步清理索引，避免标注队列展示已经不存在的事件。
        rows = connection.execute(
            "SELECT event_id FROM events WHERE session_id = ?",
            (session_id,),
        ).fetchall()
        stale = [(session_id, row["event_id"]) for row in rows if row["event_id"] not in event_ids]
        if stale:
            connection.executemany(
                "DELETE FROM events WHERE session_id = ? AND event_id = ?",
                stale,
            )


def indexed_event_ids(session_id: str) -> set[str]:
    """返回 SQLite 中已建立索引的事件 ID，用于标注队列做轻量级新鲜度检查。"""
    init_db()
    with connect() as connection:
        rows = connection.execute(
            "SELECT event_id FROM events WHERE session_id = ?",
            (session_id,),
        ).fetchall()
    return {str(row["event_id"]) for row in rows}


def _cleaning_values(result: dict[str, Any], session_id: str, run_id: str | None) -> tuple[Any, ...]:
    audio = result.get("audio") or {}
    radar = result.get("radar") or {}
    quality = radar.get("quality") or {}
    quality_value = quality.get("grade") if isinstance(quality, dict) else quality
    heart_rate = result.get("heart_rate") or {}
    now = storage.now_iso()
    return (
        session_id,
        result.get("event_id"),
        run_id,
        result.get("suggestion") or "pending",
        audio.get("label"),
        _to_float(audio.get("snore_score")),
        _to_float(audio.get("board_confidence")),
        quality_value,
        _to_int(radar.get("frame_count")),
        _to_float(radar.get("loss_ratio")),
        heart_rate.get("status"),
        result.get("reason"),
        json.dumps(result, ensure_ascii=False, sort_keys=True),
        now,
        now,
    )


def replace_cleaning_results(session_id: str, run_id: str | None, results: list[dict[str, Any]]) -> None:
    init_db()
    with connect() as connection:
        for result in results:
            if not result.get("event_id"):
                continue
            connection.execute(
                """
                INSERT INTO cleaning_results (
                    session_id, event_id, run_id, suggestion, audio_label, snore_score,
                    board_confidence, radar_quality, radar_frame_count, radar_loss_ratio,
                    heart_rate_status, reason, payload_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(session_id, event_id) DO UPDATE SET
                    run_id=excluded.run_id,
                    suggestion=excluded.suggestion,
                    audio_label=excluded.audio_label,
                    snore_score=excluded.snore_score,
                    board_confidence=excluded.board_confidence,
                    radar_quality=excluded.radar_quality,
                    radar_frame_count=excluded.radar_frame_count,
                    radar_loss_ratio=excluded.radar_loss_ratio,
                    heart_rate_status=excluded.heart_rate_status,
                    reason=excluded.reason,
                    payload_json=excluded.payload_json,
                    updated_at=excluded.updated_at
                """,
                _cleaning_values(result, session_id, run_id),
            )


def latest_cleaning_results_by_event(session_id: str) -> dict[str, dict[str, Any]]:
    init_db()
    with connect() as connection:
        rows = connection.execute(
            "SELECT event_id, payload_json FROM cleaning_results WHERE session_id = ?",
            (session_id,),
        ).fetchall()
    results: dict[str, dict[str, Any]] = {}
    for row in rows:
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except json.JSONDecodeError:
            payload = {}
        if payload:
            results[str(row["event_id"])] = payload
    return results


def save_annotation(record: dict[str, Any]) -> None:
    init_db()
    payload_json = json.dumps(record, ensure_ascii=False, sort_keys=True)
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO annotations (
                session_id, event_id, event_label, audio_quality, radar_quality,
                radar_observation, heart_rate_quality, heart_rate_response, fusion_grade,
                note, annotator, revision, annotated_at, updated_at, payload_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id, event_id) DO UPDATE SET
                event_label=excluded.event_label,
                audio_quality=excluded.audio_quality,
                radar_quality=excluded.radar_quality,
                radar_observation=excluded.radar_observation,
                heart_rate_quality=excluded.heart_rate_quality,
                heart_rate_response=excluded.heart_rate_response,
                fusion_grade=excluded.fusion_grade,
                note=excluded.note,
                annotator=excluded.annotator,
                revision=excluded.revision,
                annotated_at=excluded.annotated_at,
                updated_at=excluded.updated_at,
                payload_json=excluded.payload_json
            """,
            (
                record.get("session_id"),
                record.get("event_id"),
                record.get("event_label"),
                record.get("audio_quality"),
                record.get("radar_quality"),
                record.get("radar_observation"),
                record.get("heart_rate_quality"),
                record.get("heart_rate_response"),
                record.get("fusion_grade"),
                record.get("note"),
                record.get("annotator"),
                _to_int(record.get("revision")) or 1,
                record.get("annotated_at"),
                record.get("updated_at"),
                payload_json,
            ),
        )
        connection.execute(
            """
            INSERT INTO annotation_history (session_id, event_id, payload_json, annotator, revision, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                record.get("session_id"),
                record.get("event_id"),
                payload_json,
                record.get("annotator"),
                _to_int(record.get("revision")) or 1,
                record.get("updated_at") or storage.now_iso(),
            ),
        )


def latest_annotations(session_id: str) -> dict[str, dict[str, Any]]:
    init_db()
    with connect() as connection:
        rows = connection.execute(
            "SELECT event_id, payload_json FROM annotations WHERE session_id = ?",
            (session_id,),
        ).fetchall()
    latest: dict[str, dict[str, Any]] = {}
    for row in rows:
        try:
            payload = json.loads(row["payload_json"] or "{}")
        except json.JSONDecodeError:
            payload = {}
        if payload:
            latest[str(row["event_id"])] = payload
    return latest


def get_annotation(session_id: str, event_id: str) -> dict[str, Any] | None:
    init_db()
    with connect() as connection:
        row = connection.execute(
            "SELECT payload_json FROM annotations WHERE session_id = ? AND event_id = ?",
            (session_id, event_id),
        ).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row["payload_json"] or "{}")
    except json.JSONDecodeError:
        return None


def _row_payload(row: sqlite3.Row) -> dict[str, Any]:
    annotation = None
    if row["annotation_payload"]:
        try:
            annotation = json.loads(row["annotation_payload"])
        except json.JSONDecodeError:
            annotation = None
    cleaning_payload = None
    if row["cleaning_payload"]:
        try:
            cleaning_payload = json.loads(row["cleaning_payload"])
        except json.JSONDecodeError:
            cleaning_payload = None

    suggestion = row["suggestion"] or "pending"
    return {
        "session_id": row["session_id"],
        "event_id": row["event_id"],
        "annotation_status": "labeled" if annotation else "unlabeled",
        "annotation": annotation,
        "suggestion": suggestion,
        "cleaning": {"status": "ready", "suggestion": suggestion} if cleaning_payload else {"status": "missing"},
        "files": {
            "audio_wav": bool(row["has_audio"]),
            "audio_meta": bool(row["has_audio"]),
            "radar_bin": bool(row["has_radar"]),
            "heart_rate_dir": row["heart_rate_path"] is not None,
        },
        "audio": (cleaning_payload or {}).get("audio") or {},
        "radar": (cleaning_payload or {}).get("radar") or {},
        "heart_rate": (cleaning_payload or {}).get("heart_rate") or {},
        "fusion_grade": (annotation or {}).get("fusion_grade") or "unlabeled",
    }


def _filter_sql(queue_filter: str) -> tuple[str, list[Any]]:
    if queue_filter == "all":
        return "", []
    if queue_filter in SUGGESTION_FILTERS:
        return "AND COALESCE(c.suggestion, 'pending') = ?", [queue_filter]
    if queue_filter == "unlabeled":
        return "AND a.event_id IS NULL", []
    if queue_filter == "labeled":
        return "AND a.event_id IS NOT NULL", []
    if queue_filter == "needs_review":
        return "AND (a.fusion_grade = 'needs_review' OR (a.event_id IS NULL AND COALESCE(c.suggestion, 'pending') = 'review'))", []
    if queue_filter == "high_quality":
        return "AND a.fusion_grade = 'high_quality'", []
    if queue_filter == "radar_missing":
        return "AND COALESCE(a.radar_quality, CASE WHEN e.has_radar = 1 THEN COALESCE(c.radar_quality, 'partially_usable') ELSE 'missing' END) = 'missing'", []
    if queue_filter == "heart_rate_missing":
        return """
            AND COALESCE(
                a.heart_rate_quality,
                CASE
                    WHEN e.has_heart_rate = 0 THEN 'missing'
                    WHEN c.heart_rate_status = 'ready' THEN 'usable'
                    WHEN c.heart_rate_status IS NOT NULL THEN c.heart_rate_status
                    ELSE 'time_mismatch'
                END
            ) = 'missing'
        """, []
    return "", []


def annotation_summary(session_id: str, search: str = "") -> dict[str, int]:
    init_db()
    normalized_search = f"%{search.strip().lower()}%" if search.strip() else None
    search_sql = "AND LOWER(e.event_id) LIKE ?" if normalized_search else ""
    params: list[Any] = [session_id]
    if normalized_search:
        params.append(normalized_search)
    with connect() as connection:
        rows = connection.execute(
            f"""
            SELECT
                COALESCE(c.suggestion, 'pending') AS suggestion,
                CASE WHEN a.event_id IS NULL THEN 0 ELSE 1 END AS labeled,
                a.fusion_grade AS fusion_grade,
                COALESCE(a.radar_quality, CASE WHEN e.has_radar = 1 THEN COALESCE(c.radar_quality, 'partially_usable') ELSE 'missing' END) AS radar_quality,
                COALESCE(
                    a.heart_rate_quality,
                    CASE
                        WHEN e.has_heart_rate = 0 THEN 'missing'
                        WHEN c.heart_rate_status = 'ready' THEN 'usable'
                        WHEN c.heart_rate_status IS NOT NULL THEN c.heart_rate_status
                        ELSE 'time_mismatch'
                    END
                ) AS heart_rate_quality
            FROM events e
            LEFT JOIN cleaning_results c ON c.session_id = e.session_id AND c.event_id = e.event_id
            LEFT JOIN annotations a ON a.session_id = e.session_id AND a.event_id = e.event_id
            WHERE e.session_id = ? {search_sql}
            """,
            params,
        ).fetchall()

    summary = {
        "total": len(rows),
        "labeled": 0,
        "unlabeled": 0,
        "high_quality": 0,
        "radar_usable": 0,
        "radar_missing": 0,
        "heart_rate_usable": 0,
        "heart_rate_missing": 0,
        "keep": 0,
        "review": 0,
        "reject": 0,
        "invalid": 0,
        "pending": 0,
    }
    for row in rows:
        suggestion = row["suggestion"] if row["suggestion"] in SUGGESTION_ORDER else "pending"
        summary[suggestion] += 1
        if row["labeled"]:
            summary["labeled"] += 1
        else:
            summary["unlabeled"] += 1
        if row["fusion_grade"] == "high_quality":
            summary["high_quality"] += 1
        if row["radar_quality"] == "usable":
            summary["radar_usable"] += 1
        if row["radar_quality"] == "missing":
            summary["radar_missing"] += 1
        if row["heart_rate_quality"] == "usable":
            summary["heart_rate_usable"] += 1
        if row["heart_rate_quality"] == "missing":
            summary["heart_rate_missing"] += 1
    return summary


def annotation_queue_page(
    session_id: str,
    *,
    offset: int = 0,
    limit: int = 50,
    queue_filter: str = "all",
    search: str = "",
) -> dict[str, Any]:
    init_db()
    safe_offset = max(0, int(offset))
    safe_limit = max(1, min(200, int(limit)))
    normalized_filter = queue_filter if queue_filter in QUEUE_FILTERS else "all"
    normalized_search = search.strip().lower()
    filter_sql, filter_params = _filter_sql(normalized_filter)
    search_sql = "AND LOWER(e.event_id) LIKE ?" if normalized_search else ""
    search_params = [f"%{normalized_search}%"] if normalized_search else []
    base_params: list[Any] = [session_id, *search_params, *filter_params]

    from_sql = f"""
        FROM events e
        LEFT JOIN cleaning_results c ON c.session_id = e.session_id AND c.event_id = e.event_id
        LEFT JOIN annotations a ON a.session_id = e.session_id AND a.event_id = e.event_id
        WHERE e.session_id = ? {search_sql} {filter_sql}
    """
    with connect() as connection:
        count_row = connection.execute(f"SELECT COUNT(*) AS total {from_sql}", base_params).fetchone()
        rows = connection.execute(
            f"""
            SELECT
                e.session_id,
                e.event_id,
                e.has_audio,
                e.has_radar,
                e.has_heart_rate,
                e.heart_rate_path,
                COALESCE(c.suggestion, 'pending') AS suggestion,
                c.payload_json AS cleaning_payload,
                a.payload_json AS annotation_payload
            {from_sql}
            ORDER BY
                CASE COALESCE(c.suggestion, 'pending')
                    WHEN 'keep' THEN 0
                    WHEN 'review' THEN 1
                    WHEN 'reject' THEN 2
                    WHEN 'invalid' THEN 3
                    WHEN 'pending' THEN 4
                    ELSE 9
                END,
                e.received_at_unix_ms DESC,
                e.event_id DESC
            LIMIT ? OFFSET ?
            """,
            [*base_params, safe_limit, safe_offset],
        ).fetchall()
    total = int(count_row["total"] or 0)
    if total and safe_offset >= total:
        safe_offset = ((total - 1) // safe_limit) * safe_limit
        return annotation_queue_page(
            session_id,
            offset=safe_offset,
            limit=safe_limit,
            queue_filter=normalized_filter,
            search=search,
        )

    next_offset = safe_offset + len(rows)
    summary = annotation_summary(session_id, search=search)
    return {
        "items": [_row_payload(row) for row in rows],
        "summary": summary,
        "total": total,
        "dataset_total": summary["total"],
        "offset": safe_offset,
        "limit": safe_limit,
        "has_more": next_offset < total,
        "next_offset": next_offset if next_offset < total else None,
    }
