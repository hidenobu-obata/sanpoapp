import contextlib
import json
import os
import sqlite3
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

JST = timezone(timedelta(hours=9))

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "favorites.db"


def get_db_path() -> Path:
    env_path = os.environ.get("DB_PATH")
    db_path = Path(env_path) if env_path else DEFAULT_DB_PATH
    db_path.parent.mkdir(parents=True, exist_ok=True)
    return db_path


@contextlib.contextmanager
def _get_connection() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(str(get_db_path()))
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    with _get_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS favorites (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                memo TEXT DEFAULT '',
                transport TEXT NOT NULL,
                distance_km REAL NOT NULL,
                duration_min INTEGER NOT NULL,
                start_label TEXT DEFAULT '',
                end_label TEXT DEFAULT '',
                is_loop INTEGER DEFAULT 1,
                tags_json TEXT DEFAULT '[]',
                route_data_json TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.commit()


def list_favorites() -> List[Dict[str, Any]]:
    init_db()
    with _get_connection() as conn:
        rows = conn.execute(
            "SELECT * FROM favorites ORDER BY id DESC"
        ).fetchall()
    result = []
    for r in rows:
        result.append(
            {
                "id": r["id"],
                "name": r["name"],
                "memo": r["memo"],
                "transport": r["transport"],
                "distance_km": r["distance_km"],
                "duration_min": r["duration_min"],
                "start_label": r["start_label"],
                "end_label": r["end_label"],
                "is_loop": bool(r["is_loop"]),
                "tags": json.loads(r["tags_json"] or "[]"),
                "route_data": json.loads(r["route_data_json"]),
                "created_at": r["created_at"],
            }
        )
    return result


def create_favorite(payload: Dict[str, Any]) -> Dict[str, Any]:
    init_db()
    created_at = datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    with _get_connection() as conn:
        cursor = conn.execute(
            """
            INSERT INTO favorites (
                name, memo, transport, distance_km, duration_min,
                start_label, end_label, is_loop, tags_json, route_data_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload["name"],
                payload.get("memo", ""),
                payload["transport"],
                float(payload["distance_km"]),
                int(payload["duration_min"]),
                payload.get("start_label", ""),
                payload.get("end_label", ""),
                1 if payload.get("is_loop", True) else 0,
                json.dumps(payload.get("tags", []), ensure_ascii=False),
                json.dumps(payload["route_data"], ensure_ascii=False),
                created_at,
            ),
        )
        conn.commit()
        new_id = cursor.lastrowid
    return get_favorite(new_id)  # type: ignore[return-value]


def get_favorite(fav_id: int) -> Optional[Dict[str, Any]]:
    init_db()
    with _get_connection() as conn:
        r = conn.execute("SELECT * FROM favorites WHERE id = ?", (fav_id,)).fetchone()
    if not r:
        return None
    return {
        "id": r["id"],
        "name": r["name"],
        "memo": r["memo"],
        "transport": r["transport"],
        "distance_km": r["distance_km"],
        "duration_min": r["duration_min"],
        "start_label": r["start_label"],
        "end_label": r["end_label"],
        "is_loop": bool(r["is_loop"]),
        "tags": json.loads(r["tags_json"] or "[]"),
        "route_data": json.loads(r["route_data_json"]),
        "created_at": r["created_at"],
    }


def delete_favorite(fav_id: int) -> bool:
    init_db()
    with _get_connection() as conn:
        cursor = conn.execute("DELETE FROM favorites WHERE id = ?", (fav_id,))
        conn.commit()
        return cursor.rowcount > 0
