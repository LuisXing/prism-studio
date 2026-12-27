from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
from contextlib import contextmanager
from typing import Any, Iterator

from .config import DB_PATH, WORKER_HEARTBEAT_TIMEOUT_SEC

_DB_LOCK = threading.RLock()


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def utc_now_ts() -> float:
    return dt.datetime.now(dt.timezone.utc).timestamp()


@contextmanager
def get_conn() -> Iterator[sqlite3.Connection]:
    with _DB_LOCK:
        conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS workers (
                worker_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                provider TEXT NOT NULL DEFAULT 'colab',
                gpu_name TEXT NOT NULL DEFAULT 'Unknown GPU',
                gpu_class TEXT NOT NULL DEFAULT 'unknown',
                vram_total_mb INTEGER NOT NULL DEFAULT 0,
                vram_used_mb INTEGER NOT NULL DEFAULT 0,
                ram_total_mb INTEGER NOT NULL DEFAULT 0,
                drive_free_gb REAL,
                loaded_model_id TEXT,
                installed_models_json TEXT NOT NULL DEFAULT '[]',
                supported_tasks_json TEXT NOT NULL DEFAULT '["t2i","i2i","t2v","i2v"]',
                status TEXT NOT NULL DEFAULT 'online',
                status_message TEXT NOT NULL DEFAULT '',
                current_job_id TEXT,
                last_heartbeat REAL NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS assets (
                asset_id TEXT PRIMARY KEY,
                job_id TEXT,
                media_type TEXT NOT NULL,
                source TEXT NOT NULL DEFAULT 'studio',
                task_type TEXT,
                model_id TEXT,
                prompt TEXT,
                params_json TEXT NOT NULL DEFAULT '{}',
                filename TEXT NOT NULL,
                local_path TEXT NOT NULL,
                drive_path TEXT,
                mime_type TEXT NOT NULL,
                file_size INTEGER NOT NULL DEFAULT 0,
                width INTEGER,
                height INTEGER,
                duration_sec REAL,
                favorite INTEGER NOT NULL DEFAULT 0,
                is_demo INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS jobs (
                job_id TEXT PRIMARY KEY,
                task_type TEXT NOT NULL,
                model_id TEXT NOT NULL,
                target_worker_id TEXT,
                assigned_worker_id TEXT,
                prompt TEXT NOT NULL,
                negative_prompt TEXT NOT NULL DEFAULT '',
                params_json TEXT NOT NULL DEFAULT '{}',
                input_asset_ids_json TEXT NOT NULL DEFAULT '[]',
                status TEXT NOT NULL DEFAULT 'queued',
                progress INTEGER NOT NULL DEFAULT 0,
                stage_text TEXT NOT NULL DEFAULT '等待算力节点接单',
                output_asset_id TEXT,
                error_message TEXT,
                is_demo INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT
            );

            CREATE TABLE IF NOT EXISTS worker_commands (
                command_id TEXT PRIMARY KEY,
                worker_id TEXT NOT NULL,
                action TEXT NOT NULL,
                payload_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'pending',
                progress INTEGER NOT NULL DEFAULT 0,
                message TEXT NOT NULL DEFAULT '等待节点响应',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS access_links (
                link_id TEXT PRIMARY KEY,
                token TEXT UNIQUE NOT NULL,
                label TEXT NOT NULL,
                workspace_id TEXT NOT NULL,
                history_mode TEXT NOT NULL DEFAULT 'isolated',
                permissions_json TEXT NOT NULL DEFAULT '{}',
                jobs_used INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                expires_at TEXT,
                created_at TEXT NOT NULL,
                last_used_at TEXT
            );

            CREATE TABLE IF NOT EXISTS studio_settings (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, created_at);
            CREATE INDEX IF NOT EXISTS idx_assets_created ON assets(created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_commands_worker ON worker_commands(worker_id, status);
            CREATE INDEX IF NOT EXISTS idx_links_token ON access_links(token);
            """
        )
        # Non-destructive column migrations for multi-tenant workspace isolation
        for tbl in ("jobs", "assets"):
            cols = {r["name"] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
            if "workspace_id" not in cols:
                conn.execute(f"ALTER TABLE {tbl} ADD COLUMN workspace_id TEXT NOT NULL DEFAULT 'default'")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_jobs_ws ON jobs(workspace_id, created_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_ws ON assets(workspace_id, created_at DESC)")


def _row_to_worker(row: sqlite3.Row, active_cmd_msg: str | None = None) -> dict[str, Any]:
    now = utc_now_ts()
    timeout_sec = 1800 if active_cmd_msg else WORKER_HEARTBEAT_TIMEOUT_SEC
    stale = (now - float(row["last_heartbeat"] or 0)) > timeout_sec
    status = "offline" if stale else ("loading" if active_cmd_msg else row["status"])
    msg = (
        "连接已超时（请在 Colab 确认单元格仍在运行）"
        if stale
        else (active_cmd_msg or row["status_message"])
    )
    return {
        "worker_id": row["worker_id"],
        "name": row["name"],
        "provider": row["provider"],
        "gpu_name": row["gpu_name"],
        "gpu_class": row["gpu_class"],
        "vram_total_mb": row["vram_total_mb"],
        "vram_used_mb": row["vram_used_mb"],
        "ram_total_mb": row["ram_total_mb"],
        "drive_free_gb": row["drive_free_gb"],
        "loaded_model_id": row["loaded_model_id"],
        "installed_models": json.loads(row["installed_models_json"] or "[]"),
        "supported_tasks": json.loads(row["supported_tasks_json"] or "[]"),
        "status": status,
        "status_message": msg,
        "current_job_id": None if stale else row["current_job_id"],
        "last_heartbeat": row["last_heartbeat"],
        "seconds_since_heartbeat": max(0, int(now - float(row["last_heartbeat"] or 0))),
        "created_at": row["created_at"],
    }


def _row_to_asset(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "asset_id": row["asset_id"],
        "job_id": row["job_id"],
        "workspace_id": row["workspace_id"] if "workspace_id" in row.keys() else "default",
        "media_type": row["media_type"],
        "source": row["source"],
        "task_type": row["task_type"],
        "model_id": row["model_id"],
        "prompt": row["prompt"],
        "params": json.loads(row["params_json"] or "{}"),
        "filename": row["filename"],
        "local_path": row["local_path"],
        "drive_path": row["drive_path"],
        "mime_type": row["mime_type"],
        "file_size": row["file_size"],
        "width": row["width"],
        "height": row["height"],
        "duration_sec": row["duration_sec"],
        "favorite": bool(row["favorite"]),
        "is_demo": bool(row["is_demo"]),
        "url": f"/api/media/{row['asset_id']}",
        "created_at": row["created_at"],
    }


def _row_to_job(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "job_id": row["job_id"],
        "workspace_id": row["workspace_id"] if "workspace_id" in row.keys() else "default",
        "task_type": row["task_type"],
        "model_id": row["model_id"],
        "target_worker_id": row["target_worker_id"],
        "assigned_worker_id": row["assigned_worker_id"],
        "prompt": row["prompt"],
        "negative_prompt": row["negative_prompt"],
        "params": json.loads(row["params_json"] or "{}"),
        "input_asset_ids": json.loads(row["input_asset_ids_json"] or "[]"),
        "status": row["status"],
        "progress": row["progress"],
        "stage_text": row["stage_text"],
        "output_asset_id": row["output_asset_id"],
        "output_url": f"/api/media/{row['output_asset_id']}" if row["output_asset_id"] else None,
        "error_message": row["error_message"],
        "is_demo": bool(row["is_demo"]),
        "created_at": row["created_at"],
        "started_at": row["started_at"],
        "finished_at": row["finished_at"],
    }


def _row_to_command(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "command_id": row["command_id"],
        "worker_id": row["worker_id"],
        "action": row["action"],
        "payload": json.loads(row["payload_json"] or "{}"),
        "status": row["status"],
        "progress": row["progress"],
        "message": row["message"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def upsert_worker(data: dict[str, Any]) -> dict[str, Any]:
    now_iso = utc_now_iso()
    now_ts = utc_now_ts()
    with get_conn() as conn:
        existing = conn.execute("SELECT created_at FROM workers WHERE worker_id = ?", (data["worker_id"],)).fetchone()
        created_at = existing["created_at"] if existing else now_iso
        conn.execute(
            """
            INSERT INTO workers (
                worker_id, name, provider, gpu_name, gpu_class,
                vram_total_mb, vram_used_mb, ram_total_mb, drive_free_gb,
                loaded_model_id, installed_models_json, supported_tasks_json,
                status, status_message, current_job_id, last_heartbeat, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(worker_id) DO UPDATE SET
                name=excluded.name,
                provider=excluded.provider,
                gpu_name=excluded.gpu_name,
                gpu_class=excluded.gpu_class,
                vram_total_mb=excluded.vram_total_mb,
                vram_used_mb=excluded.vram_used_mb,
                ram_total_mb=excluded.ram_total_mb,
                drive_free_gb=excluded.drive_free_gb,
                loaded_model_id=excluded.loaded_model_id,
                installed_models_json=excluded.installed_models_json,
                supported_tasks_json=excluded.supported_tasks_json,
                status=excluded.status,
                status_message=excluded.status_message,
                current_job_id=excluded.current_job_id,
                last_heartbeat=excluded.last_heartbeat
            """,
            (
                data["worker_id"],
                data.get("name") or data["worker_id"],
                data.get("provider") or "colab",
                data.get("gpu_name") or "Unknown GPU",
                data.get("gpu_class") or "unknown",
                int(data.get("vram_total_mb") or 0),
                int(data.get("vram_used_mb") or 0),
                int(data.get("ram_total_mb") or 0),
                data.get("drive_free_gb"),
                data.get("loaded_model_id"),
                json.dumps(data.get("installed_models") or [], ensure_ascii=False),
                json.dumps(data.get("supported_tasks") or ["t2i", "i2i", "t2v", "i2v"], ensure_ascii=False),
                data.get("status") or "online",
                data.get("status_message") or "就绪",
                data.get("current_job_id"),
                now_ts,
                created_at,
            ),
        )
        row = conn.execute("SELECT * FROM workers WHERE worker_id = ?", (data["worker_id"],)).fetchone()
        return _row_to_worker(row)


def list_workers() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM workers ORDER BY last_heartbeat DESC").fetchall()
        cmd_rows = conn.execute(
            "SELECT worker_id, message FROM worker_commands WHERE status = 'running' ORDER BY updated_at DESC"
        ).fetchall()
        active_cmds: dict[str, str] = {}
        for cr in cmd_rows:
            active_cmds.setdefault(cr["worker_id"], cr["message"])
        return [_row_to_worker(r, active_cmds.get(r["worker_id"])) for r in rows]


def get_worker(worker_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM workers WHERE worker_id = ?", (worker_id,)).fetchone()
        if not row:
            return None
        cr = conn.execute(
            "SELECT message FROM worker_commands WHERE worker_id = ? AND status = 'running' ORDER BY updated_at DESC LIMIT 1",
            (worker_id,),
        ).fetchone()
        return _row_to_worker(row, cr["message"] if cr else None)


def remove_worker(worker_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM workers WHERE worker_id = ?", (worker_id,))
        return cur.rowcount > 0


def insert_asset(asset: dict[str, Any]) -> dict[str, Any]:
    with get_conn() as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO assets (
                asset_id, job_id, workspace_id, media_type, source, task_type, model_id, prompt,
                params_json, filename, local_path, drive_path, mime_type,
                file_size, width, height, duration_sec, favorite, is_demo, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                asset["asset_id"],
                asset.get("job_id"),
                asset.get("workspace_id") or "default",
                asset["media_type"],
                asset.get("source") or "studio",
                asset.get("task_type"),
                asset.get("model_id"),
                asset.get("prompt"),
                json.dumps(asset.get("params") or {}, ensure_ascii=False),
                asset["filename"],
                asset["local_path"],
                asset.get("drive_path"),
                asset["mime_type"],
                int(asset.get("file_size") or 0),
                asset.get("width"),
                asset.get("height"),
                asset.get("duration_sec"),
                1 if asset.get("favorite") else 0,
                1 if asset.get("is_demo") else 0,
                asset.get("created_at") or utc_now_iso(),
            ),
        )
        row = conn.execute("SELECT * FROM assets WHERE asset_id = ?", (asset["asset_id"],)).fetchone()
        return _row_to_asset(row)


def get_asset(asset_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM assets WHERE asset_id = ?", (asset_id,)).fetchone()
        return _row_to_asset(row) if row else None


def find_asset_by_local_path(local_path: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM assets WHERE local_path = ?", (local_path,)).fetchone()
        return _row_to_asset(row) if row else None


def list_assets(
    media_type: str | None = None,
    task_type: str | None = None,
    source: str | None = None,
    favorite_only: bool = False,
    query: str | None = None,
    limit: int = 120,
    workspace_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = ["source != 'upload'"]
    params: list[Any] = []
    if source and source != "all":
        clauses = ["source = ?"]
        params.append(source)
    if workspace_ids is not None:
        if not workspace_ids:
            return []
        placeholders = ",".join("?" for _ in workspace_ids)
        clauses.append(f"workspace_id IN ({placeholders})")
        params.extend(workspace_ids)
    if media_type and media_type != "all":
        clauses.append("media_type = ?")
        params.append(media_type)
    if task_type and task_type != "all":
        clauses.append("task_type = ?")
        params.append(task_type)
    if favorite_only:
        clauses.append("favorite = 1")
    if query:
        clauses.append("(prompt LIKE ? OR filename LIKE ? OR model_id LIKE ?)")
        like = f"%{query}%"
        params.extend([like, like, like])
    where_sql = " AND ".join(clauses)
    with get_conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM assets WHERE {where_sql} ORDER BY created_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
        return [_row_to_asset(r) for r in rows]


def toggle_asset_favorite(asset_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT favorite FROM assets WHERE asset_id = ?", (asset_id,)).fetchone()
        if not row:
            return None
        new_val = 0 if row["favorite"] else 1
        conn.execute("UPDATE assets SET favorite = ? WHERE asset_id = ?", (new_val, asset_id))
        updated = conn.execute("SELECT * FROM assets WHERE asset_id = ?", (asset_id,)).fetchone()
        return _row_to_asset(updated)


def delete_asset_record(asset_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM assets WHERE asset_id = ?", (asset_id,))
        return cur.rowcount > 0


def create_job(job: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO jobs (
                job_id, workspace_id, task_type, model_id, target_worker_id, assigned_worker_id,
                prompt, negative_prompt, params_json, input_asset_ids_json,
                status, progress, stage_text, is_demo, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                job["job_id"],
                job.get("workspace_id") or "default",
                job["task_type"],
                job["model_id"],
                job.get("target_worker_id"),
                job.get("assigned_worker_id"),
                job["prompt"],
                job.get("negative_prompt") or "",
                json.dumps(job.get("params") or {}, ensure_ascii=False),
                json.dumps(job.get("input_asset_ids") or [], ensure_ascii=False),
                job.get("status") or "queued",
                int(job.get("progress") or 0),
                job.get("stage_text") or "排队中，等待 GPU 算力节点认领",
                1 if job.get("is_demo") else 0,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job["job_id"],)).fetchone()
        return _row_to_job(row)


def get_job(job_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        return _row_to_job(row) if row else None


def list_jobs(limit: int = 50, workspace_ids: list[str] | None = None) -> list[dict[str, Any]]:
    with get_conn() as conn:
        if workspace_ids is not None:
            if not workspace_ids:
                return []
            placeholders = ",".join("?" for _ in workspace_ids)
            rows = conn.execute(
                f"SELECT * FROM jobs WHERE workspace_id IN ({placeholders}) ORDER BY created_at DESC LIMIT ?",
                (*workspace_ids, limit),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [_row_to_job(r) for r in rows]


def update_job(job_id: str, **fields: Any) -> dict[str, Any] | None:
    allowed = {
        "target_worker_id",
        "assigned_worker_id",
        "status",
        "progress",
        "stage_text",
        "output_asset_id",
        "error_message",
        "started_at",
        "finished_at",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return get_job(job_id)
    set_sql = ", ".join(f"{k} = ?" for k in updates)
    with get_conn() as conn:
        conn.execute(f"UPDATE jobs SET {set_sql} WHERE job_id = ?", (*updates.values(), job_id))
        row = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row and row["assigned_worker_id"] and updates.get("status") not in ("failed", "cancelled"):
            conn.execute(
                "UPDATE workers SET last_heartbeat = ? WHERE worker_id = ?",
                (utc_now_ts(), row["assigned_worker_id"]),
            )
        return _row_to_job(row) if row else None


def claim_next_job_for_worker(worker_id: str, supported_tasks: list[str]) -> dict[str, Any] | None:
    """Atomically claim the oldest queued non-demo job matching this worker."""
    with get_conn() as conn:
        rows = conn.execute(
            """
            SELECT * FROM jobs
            WHERE status = 'queued' AND is_demo = 0
              AND (target_worker_id IS NULL OR target_worker_id = '' OR target_worker_id = ?)
            ORDER BY created_at ASC
            LIMIT 10
            """,
            (worker_id,),
        ).fetchall()
        for row in rows:
            if row["task_type"] in supported_tasks:
                now = utc_now_iso()
                conn.execute(
                    """
                    UPDATE jobs
                    SET status = 'claimed',
                        assigned_worker_id = ?,
                        stage_text = '已被 GPU 节点认领，准备推理',
                        progress = 5,
                        started_at = ?
                    WHERE job_id = ? AND status = 'queued'
                    """,
                    (worker_id, now, row["job_id"]),
                )
                updated = conn.execute("SELECT * FROM jobs WHERE job_id = ?", (row["job_id"],)).fetchone()
                return _row_to_job(updated)
    return None


def create_command(command_id: str, worker_id: str, action: str, payload: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO worker_commands (command_id, worker_id, action, payload_json, status, progress, message, created_at, updated_at)
            VALUES (?, ?, ?, ?, 'pending', 0, '指令已下发，等待 Colab 节点拉取', ?, ?)
            """,
            (command_id, worker_id, action, json.dumps(payload, ensure_ascii=False), now, now),
        )
        row = conn.execute("SELECT * FROM worker_commands WHERE command_id = ?", (command_id,)).fetchone()
        return _row_to_command(row)


def claim_next_command_for_worker(worker_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT * FROM worker_commands
            WHERE worker_id = ? AND status = 'pending'
            ORDER BY created_at ASC
            LIMIT 1
            """,
            (worker_id,),
        ).fetchone()
        if not row:
            return None
        now = utc_now_iso()
        conn.execute(
            "UPDATE worker_commands SET status = 'running', message = '节点正在执行指令', updated_at = ? WHERE command_id = ?",
            (now, row["command_id"]),
        )
        updated = conn.execute("SELECT * FROM worker_commands WHERE command_id = ?", (row["command_id"],)).fetchone()
        return _row_to_command(updated)


def update_command(command_id: str, status: str, progress: int, message: str) -> dict[str, Any] | None:
    now = utc_now_iso()
    now_ts = utc_now_ts()
    with get_conn() as conn:
        conn.execute(
            """
            UPDATE worker_commands
            SET status = ?, progress = ?, message = ?, updated_at = ?
            WHERE command_id = ?
            """,
            (status, int(progress), message, now, command_id),
        )
        row = conn.execute("SELECT * FROM worker_commands WHERE command_id = ?", (command_id,)).fetchone()
        if row:
            conn.execute(
                "UPDATE workers SET last_heartbeat = ?, status_message = ? WHERE worker_id = ?",
                (now_ts, message, row["worker_id"]),
            )
        return _row_to_command(row) if row else None


def list_commands(limit: int = 30) -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM worker_commands ORDER BY created_at DESC LIMIT ?", (limit,)).fetchall()
        return [_row_to_command(r) for r in rows]


# ---------- Multi-Tenant Isolated Access Links & Settings ----------
def get_setting(key: str, default: Any = None) -> Any:
    with get_conn() as conn:
        row = conn.execute("SELECT value_json FROM studio_settings WHERE key = ?", (key,)).fetchone()
        if not row:
            return default
        try:
            return json.loads(row["value_json"])
        except Exception:
            return default


def set_setting(key: str, value: Any) -> Any:
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO studio_settings (key, value_json) VALUES (?, ?)",
            (key, json.dumps(value, ensure_ascii=False)),
        )
    return value


def _row_to_access_link(row: sqlite3.Row) -> dict[str, Any]:
    perms = json.loads(row["permissions_json"] or "{}")
    return {
        "link_id": row["link_id"],
        "token": row["token"],
        "label": row["label"],
        "workspace_id": row["workspace_id"],
        "history_mode": row["history_mode"],
        "permissions": {
            "allowed_tasks": perms.get("allowed_tasks") or ["t2i", "i2i", "t2v", "i2v"],
            "allowed_models": perms.get("allowed_models") or [],
            "allowed_gpus": perms.get("allowed_gpus") or [],
            "allow_auto_boot": bool(perms.get("allow_auto_boot", True)),
            "allow_compute_tab": bool(perms.get("allow_compute_tab", True)),
            "allow_delete_assets": bool(perms.get("allow_delete_assets", True)),
            "allow_download": bool(perms.get("allow_download", True)),
            "max_jobs": int(perms.get("max_jobs") or 0),
        },
        "jobs_used": int(row["jobs_used"] or 0),
        "is_active": bool(row["is_active"]),
        "expires_at": row["expires_at"],
        "created_at": row["created_at"],
        "last_used_at": row["last_used_at"],
    }


def create_access_link(data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO access_links (
                link_id, token, label, workspace_id, history_mode,
                permissions_json, jobs_used, is_active, expires_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 0, 1, ?, ?)
            """,
            (
                data["link_id"],
                data["token"],
                data["label"],
                data["workspace_id"],
                data.get("history_mode") or "isolated",
                json.dumps(data.get("permissions") or {}, ensure_ascii=False),
                data.get("expires_at"),
                now,
            ),
        )
        row = conn.execute("SELECT * FROM access_links WHERE link_id = ?", (data["link_id"],)).fetchone()
        return _row_to_access_link(row)


def list_access_links() -> list[dict[str, Any]]:
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM access_links ORDER BY created_at DESC").fetchall()
        links = [_row_to_access_link(r) for r in rows]
        for lnk in links:
            ws = lnk["workspace_id"]
            lnk["asset_count"] = conn.execute(
                "SELECT COUNT(*) FROM assets WHERE workspace_id = ? AND source != 'upload'", (ws,)
            ).fetchone()[0]
            lnk["job_count"] = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE workspace_id = ?", (ws,)
            ).fetchone()[0]
        return links


def get_access_link_by_token(token: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM access_links WHERE token = ?", (token,)).fetchone()
        return _row_to_access_link(row) if row else None


def get_access_link_by_id(link_id: str) -> dict[str, Any] | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM access_links WHERE link_id = ?", (link_id,)).fetchone()
        return _row_to_access_link(row) if row else None


def update_access_link(link_id: str, **fields: Any) -> dict[str, Any] | None:
    updates: dict[str, Any] = {}
    if "label" in fields and fields["label"] is not None:
        updates["label"] = fields["label"]
    if "history_mode" in fields and fields["history_mode"] is not None:
        updates["history_mode"] = fields["history_mode"]
    if "permissions" in fields and fields["permissions"] is not None:
        updates["permissions_json"] = json.dumps(fields["permissions"], ensure_ascii=False)
    if "is_active" in fields and fields["is_active"] is not None:
        updates["is_active"] = 1 if fields["is_active"] else 0
    if "expires_at" in fields:
        updates["expires_at"] = fields["expires_at"]
    if not updates:
        return get_access_link_by_id(link_id)
    set_sql = ", ".join(f"{k} = ?" for k in updates)
    with get_conn() as conn:
        conn.execute(f"UPDATE access_links SET {set_sql} WHERE link_id = ?", (*updates.values(), link_id))
        row = conn.execute("SELECT * FROM access_links WHERE link_id = ?", (link_id,)).fetchone()
        return _row_to_access_link(row) if row else None


def touch_access_link_usage(link_id: str, increment_jobs: bool = False) -> None:
    now = utc_now_iso()
    with get_conn() as conn:
        if increment_jobs:
            conn.execute(
                "UPDATE access_links SET jobs_used = jobs_used + 1, last_used_at = ? WHERE link_id = ?",
                (now, link_id),
            )
        else:
            conn.execute(
                "UPDATE access_links SET last_used_at = ? WHERE link_id = ?",
                (now, link_id),
            )


def delete_access_link(link_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM access_links WHERE link_id = ?", (link_id,))
        return cur.rowcount > 0


def purge_workspace_records(workspace_id: str) -> list[str]:
    """Delete all jobs & assets for one isolated workspace and return local file paths to unlink."""
    with get_conn() as conn:
        rows = conn.execute("SELECT local_path FROM assets WHERE workspace_id = ?", (workspace_id,)).fetchall()
        paths = [r["local_path"] for r in rows if r["local_path"]]
        conn.execute("DELETE FROM jobs WHERE workspace_id = ?", (workspace_id,))
        conn.execute("DELETE FROM assets WHERE workspace_id = ?", (workspace_id,))
        return paths
