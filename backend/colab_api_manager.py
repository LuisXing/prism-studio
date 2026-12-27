from __future__ import annotations

import asyncio
import datetime as dt
import json
import os
import socket
import ssl
import time
import urllib.parse
import uuid
from pathlib import Path
from typing import Any

import httpx
import websockets

from .config import RUNTIME_DATA_DIR, WORKER_TOKEN, get_public_url
from .db import list_jobs, list_workers, remove_worker, update_job, utc_now_iso

COLAB_API_BASE = "https://colaboratory.googleapis.com/v1beta"
COLAB_V1_BASE = "https://colaboratory.googleapis.com/v1"
DRIVE_API_BASE = "https://www.googleapis.com/drive/v3"
OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
PROXY_HEADER = "X-Colab-Runtime-Proxy-Token"

COLAB_OAUTH_PATH = RUNTIME_DATA_DIR / "colab_oauth.json"
COLAB_API_STATE_PATH = RUNTIME_DATA_DIR / "colab_api_state.json"

# Friendly hardware metadata for client & admin presentation
ACCEL_META: dict[str, dict[str, Any]] = {
    "T4": {
        "gpu_name": "NVIDIA T4 · 16GB",
        "gpu_class": "t4-16",
        "vram_total_mb": 16384,
        "ram_total_mb": 13312,
        "est_cu_hr": 1.1,
        "supported_tasks": ["t2i", "i2i", "t2v", "chat"],
        "tier_label": "轻量省算力（对话 8B / 视频 1.3B / FLUX）",
    },
    "L4": {
        "gpu_name": "NVIDIA L4 · 24GB",
        "gpu_class": "l4-24",
        "vram_total_mb": 24576,
        "ram_total_mb": 54272,
        "est_cu_hr": 4.8,
        "supported_tasks": ["t2i", "i2i", "t2v", "i2v", "chat"],
        "tier_label": "高性价比主力（8-bit 整卡跑 Qwen 2.1 & 8B 对话）",
    },
    "G4": {
        "gpu_name": "NVIDIA G4 · 24GB+",
        "gpu_class": "g4-24",
        "vram_total_mb": 24576,
        "ram_total_mb": 54272,
        "est_cu_hr": 5.5,
        "supported_tasks": ["t2i", "i2i", "t2v", "i2v", "chat"],
        "tier_label": "新一代主力显卡",
    },
    "A100": {
        "gpu_name": "NVIDIA A100 · 40GB",
        "gpu_class": "a100-40",
        "vram_total_mb": 40960,
        "ram_total_mb": 85504,
        "est_cu_hr": 7.0,
        "supported_tasks": ["t2i", "i2i", "t2v", "i2v", "chat"],
        "tier_label": "旗舰高速卡（极速 2K / MiniMax-H3 音画视频 / 27B 对话）",
    },
    "H100": {
        "gpu_name": "NVIDIA H100 · 80GB",
        "gpu_class": "h100-80",
        "vram_total_mb": 81920,
        "ram_total_mb": 170000,
        "est_cu_hr": 13.0,
        "supported_tasks": ["t2i", "i2i", "t2v", "i2v", "chat"],
        "tier_label": "顶配算力卡（整卡 BF16 / 旗舰视频）",
    },
}

DEFAULT_STATE: dict[str, Any] = {
    "auto_boot_enabled": True,
    "idle_shutdown_minutes": 15,
    "default_accelerator": "L4",
    "quantize_8bit": True,
    "enabled_accelerators": ["L4", "A100"],
    "subscription_tier": "",
    "eligible_specs": [],
    "drive_models": [],
    "active_runtimes": [],
    "runtime_worker_map": {},  # runtime_name -> {worker_id, accelerator, started_at, last_activity_ts, kernel_id, boot_state, boot_message}
    "boot_status": {},  # accelerator -> {state, stage, progress, step_index, started_ts, log_tail, error, updated_at}
    "last_synced_at": None,
    "last_error": None,
}

# In-memory token & boot coordination (single-process uvicorn)
_ACCESS_TOKEN_CACHE: dict[str, Any] = {"token": None, "expires_at": 0.0}
_BOOT_LOCK = asyncio.Lock()
_BOOTING_ACCELS: dict[str, dict[str, Any]] = {}  # accelerator -> {state, stage, progress, step_index, started_ts, runtime_name, log_tail, error}


def _default_control_plane_url() -> str:
    env_url = (os.environ.get("PRISM_PUBLIC_URL") or "").strip().rstrip("/")
    if env_url.startswith("http"):
        return env_url
    pub = get_public_url()
    if pub:
        return pub.rstrip("/")
    return "http://127.0.0.1:8787"


def load_oauth_creds() -> dict[str, Any] | None:
    if not COLAB_OAUTH_PATH.exists():
        return None
    try:
        data = json.loads(COLAB_OAUTH_PATH.read_text(encoding="utf-8"))
        if data.get("client_id") and data.get("client_secret") and data.get("refresh_token"):
            return data
    except Exception:
        return None
    return None


def save_oauth_creds(data: dict[str, Any]) -> None:
    COLAB_OAUTH_PATH.parent.mkdir(parents=True, exist_ok=True)
    COLAB_OAUTH_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(COLAB_OAUTH_PATH, 0o600)
    except OSError:
        pass
    _ACCESS_TOKEN_CACHE["token"] = None
    _ACCESS_TOKEN_CACHE["expires_at"] = 0.0


def load_colab_api_state() -> dict[str, Any]:
    state = dict(DEFAULT_STATE)
    if COLAB_API_STATE_PATH.exists():
        try:
            saved = json.loads(COLAB_API_STATE_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                state.update(saved)
        except Exception:
            pass
    return state


def save_colab_api_state(patch: dict[str, Any]) -> dict[str, Any]:
    state = load_colab_api_state()
    state.update(patch)
    COLAB_API_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    COLAB_API_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    return state


def is_colab_auto_worker_id(worker_id: str | None) -> bool:
    return bool(worker_id and worker_id.startswith("colab-auto-"))


def accel_from_auto_worker_id(worker_id: str) -> str:
    return worker_id.removeprefix("colab-auto-").upper()


async def get_fresh_access_token(force_refresh: bool = False) -> str:
    now = time.time()
    if (
        not force_refresh
        and _ACCESS_TOKEN_CACHE.get("token")
        and float(_ACCESS_TOKEN_CACHE.get("expires_at") or 0) > now + 90
    ):
        return str(_ACCESS_TOKEN_CACHE["token"])

    creds = load_oauth_creds()
    if not creds:
        raise RuntimeError("尚未完成 Google Colab API OAuth 授权，请先运行一键授权脚本。")

    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(
            OAUTH_TOKEN_URL,
            data={
                "client_id": creds["client_id"],
                "client_secret": creds["client_secret"],
                "refresh_token": creds["refresh_token"],
                "grant_type": "refresh_token",
            },
        )
        if resp.status_code != 200:
            detail = resp.text[:300]
            if "invalid_grant" in detail:
                raise RuntimeError(
                    "Google OAuth 授权令牌已过期或被撤销（Testing 模式测试令牌 7 天失效），请重新双击「一键授权Colab_API.cmd」刷新。"
                )
            raise RuntimeError(f"刷新 Google OAuth Token 失败 ({resp.status_code}): {detail}")
        tok_data = resp.json()
        access_token = tok_data["access_token"]
        expires_in = int(tok_data.get("expires_in") or 3600)
        _ACCESS_TOKEN_CACHE["token"] = access_token
        _ACCESS_TOKEN_CACHE["expires_at"] = now + expires_in
        return access_token


async def _colab_request(
    method: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    json_body: dict[str, Any] | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    token = await get_fresh_access_token()
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.request(
            method,
            url,
            params=params,
            json=json_body,
            headers={"Authorization": f"Bearer {token}"},
        )
        if resp.status_code == 401:
            token = await get_fresh_access_token(force_refresh=True)
            resp = await client.request(
                method,
                url,
                params=params,
                json=json_body,
                headers={"Authorization": f"Bearer {token}"},
            )
        if resp.status_code >= 400:
            raise RuntimeError(f"Colab API {method} {url} 失败 ({resp.status_code}): {resp.text[:400]}")
        if not resp.text.strip():
            return {}
        return resp.json()


async def _scan_drive_weights_via_api(access_token: str) -> list[str]:
    """Check MyDrive/AI_models/weights via Google Drive REST API to see ready model folders."""
    from .catalog import MODEL_CATALOG

    headers = {"Authorization": f"Bearer {access_token}"}
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            async def _find_folder(name: str, parent_id: str) -> str | None:
                q = f"name = '{name}' and '{parent_id}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
                r = await client.get(
                    f"{DRIVE_API_BASE}/files",
                    params={"q": q, "fields": "files(id,name)", "pageSize": 5},
                    headers=headers,
                )
                if r.status_code != 200:
                    return None
                files = r.json().get("files") or []
                return files[0]["id"] if files else None

            ai_models_id = await _find_folder("AI_models", "root")
            if not ai_models_id:
                return []
            weights_id = await _find_folder("weights", ai_models_id)
            if not weights_id:
                return []

            r = await client.get(
                f"{DRIVE_API_BASE}/files",
                params={
                    "q": f"'{weights_id}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false",
                    "fields": "files(id,name)",
                    "pageSize": 100,
                },
                headers=headers,
            )
            if r.status_code != 200:
                return []
            folder_names = {f["name"] for f in (r.json().get("files") or [])}
            ready: list[str] = []
            for m in MODEL_CATALOG:
                if m["local_dir_name"] in folder_names:
                    extra = m.get("extra_dir_name")
                    if not extra or extra in folder_names:
                        ready.append(m["id"])
            return ready
    except Exception:
        return []


def _dedupe_gpu_specs(raw_specs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse standard/highmem specs per GPU accelerator, keeping all eligible shapes for fallback."""
    by_accel: dict[str, dict[str, Any]] = {}
    for item in raw_specs:
        if not item.get("eligible"):
            continue
        key = item.get("key") or {}
        if key.get("variant") != "VARIANT_GPU":
            continue
        acc = str(key.get("accelerator") or "").upper()
        if not acc or acc == "NONE":
            continue
        existing = by_accel.get(acc)
        if existing is None:
            meta = ACCEL_META.get(
                acc,
                {
                    "gpu_name": f"NVIDIA {acc}",
                    "gpu_class": acc.lower(),
                    "vram_total_mb": 24576,
                    "ram_total_mb": 54272,
                    "est_cu_hr": 5.0,
                    "supported_tasks": ["t2i", "i2i", "t2v", "i2v"],
                    "tier_label": f"Colab {acc} GPU",
                },
            )
            by_accel[acc] = {
                "accelerator": acc,
                "key": key,
                "all_keys": [key],
                "eligible": True,
                **meta,
            }
        else:
            all_keys = list(existing.get("all_keys") or [existing["key"]])
            if key not in all_keys:
                if key.get("shape") == "SHAPE_HIGHMEM":
                    all_keys.insert(0, key)
                    existing["key"] = key
                else:
                    all_keys.append(key)
            existing["all_keys"] = all_keys
    order = {"L4": 0, "A100": 1, "G4": 2, "H100": 3, "T4": 4}
    return sorted(by_accel.values(), key=lambda x: (order.get(x["accelerator"], 99), x["accelerator"]))


async def sync_colab_api_state() -> dict[str, Any]:
    """Query Colab API v1beta for subscription, eligible GPU specs, active runtimes, and Drive weights."""
    creds = load_oauth_creds()
    if not creds:
        return save_colab_api_state({"last_error": None, "active_runtimes": []})

    try:
        sub_res, specs_res, rt_res = await asyncio.gather(
            _colab_request("GET", f"{COLAB_API_BASE}/subscription"),
            _colab_request("GET", f"{COLAB_API_BASE}/runtimespecs"),
            _colab_request("GET", f"{COLAB_API_BASE}/runtimes"),
        )
        eligible_gpus = _dedupe_gpu_specs(specs_res.get("runtimeSpecs") or [])
        runtimes_raw = rt_res.get("runtimes") or []

        # Strip sensitive proxy tokens before storing in state file
        clean_runtimes: list[dict[str, Any]] = []
        active_names: set[str] = set()
        for rt in runtimes_raw:
            rname = rt.get("name") or ""
            active_names.add(rname)
            spec = rt.get("runtimeSpec") or {}
            conn = rt.get("connectionInfo") or {}
            clean_runtimes.append(
                {
                    "name": rname,
                    "runtime_id": rname.split("/")[-1] if rname else "",
                    "variant": spec.get("variant"),
                    "accelerator": str(spec.get("accelerator") or "NONE").upper(),
                    "shape": spec.get("shape"),
                    "expire_time": conn.get("expireTime"),
                    "has_connection": bool(conn.get("url") and conn.get("token")),
                }
            )

        # Clean up stale entries from runtime_worker_map
        cur = load_colab_api_state()
        rmap = {
            k: v for k, v in (cur.get("runtime_worker_map") or {}).items() if k in active_names
        }
        # Ensure enabled_accelerators contains valid eligible GPUs on first sync
        eligible_accels = [g["accelerator"] for g in eligible_gpus]
        enabled = [a for a in (cur.get("enabled_accelerators") or []) if a in eligible_accels]
        if not enabled and eligible_accels:
            enabled = [a for a in ("L4", "A100") if a in eligible_accels] or [eligible_accels[0]]

        default_acc = cur.get("default_accelerator") or "L4"
        if eligible_accels and default_acc not in eligible_accels:
            default_acc = "L4" if "L4" in eligible_accels else eligible_accels[0]

        drive_models = cur.get("drive_models") or []
        try:
            tok = await get_fresh_access_token()
            scanned = await _scan_drive_weights_via_api(tok)
            if scanned:
                drive_models = scanned
        except Exception:
            pass

        return save_colab_api_state(
            {
                "subscription_tier": sub_res.get("tier") or "",
                "eligible_specs": eligible_gpus,
                "enabled_accelerators": enabled,
                "default_accelerator": default_acc,
                "active_runtimes": clean_runtimes,
                "runtime_worker_map": rmap,
                "drive_models": drive_models,
                "last_synced_at": utc_now_iso(),
                "last_error": None,
            }
        )
    except Exception as exc:
        return save_colab_api_state({"last_error": str(exc), "last_synced_at": utc_now_iso()})


def get_colab_api_summary(include_admin_details: bool = False) -> dict[str, Any]:
    creds = load_oauth_creds()
    state = load_colab_api_state()
    configured = creds is not None

    boot_status_persisted = state.get("boot_status") or {}
    booting_list = [
        {
            "accelerator": acc,
            "state": info.get("state", "booting"),
            "stage": info.get("stage", ""),
            "progress": info.get("progress", 0),
            "step_index": info.get("step_index", 1),
            "started_ts": info.get("started_ts"),
            "log_tail": info.get("log_tail", ""),
            "error": info.get("error"),
        }
        for acc, info in _BOOTING_ACCELS.items()
    ]

    summary: dict[str, Any] = {
        "configured": configured,
        "auto_boot_enabled": bool(state.get("auto_boot_enabled", True)),
        "idle_shutdown_minutes": int(state.get("idle_shutdown_minutes", 15)),
        "default_accelerator": state.get("default_accelerator") or "L4",
        "quantize_8bit": bool(state.get("quantize_8bit", True)),
        "enabled_accelerators": state.get("enabled_accelerators") or [],
        "eligible_specs": state.get("eligible_specs") or [],
        "drive_models": state.get("drive_models") or [],
        "booting": booting_list,
        "boot_status": boot_status_persisted,
        "active_runtime_count": len(state.get("active_runtimes") or []),
        "last_synced_at": state.get("last_synced_at"),
        "last_error": state.get("last_error"),
    }

    if include_admin_details:
        rmap = state.get("runtime_worker_map") or {}
        now_ts = time.time()
        enriched_rts = []
        for rt in state.get("active_runtimes") or []:
            meta = rmap.get(rt["name"]) or {}
            last_act = float(meta.get("last_activity_ts") or meta.get("started_ts") or now_ts)
            enriched_rts.append(
                {
                    **rt,
                    "worker_id": meta.get("worker_id"),
                    "started_at": meta.get("started_at"),
                    "boot_state": meta.get("boot_state", "running"),
                    "boot_message": meta.get("boot_message", ""),
                    "idle_minutes": round(max(0.0, (now_ts - last_act) / 60.0), 1),
                }
            )
        summary.update(
            {
                "account_email": (creds or {}).get("account_email") or "",
                "subscription_tier": state.get("subscription_tier") or "",
                "active_runtimes": enriched_rts,
            }
        )

    return summary


def get_virtual_colab_auto_workers(real_workers: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Expose enabled Colab API GPUs cleanly as on-demand cloud GPU cards when no matching live GPU is up."""
    creds = load_oauth_creds()
    if not creds:
        return []
    state = load_colab_api_state()
    if not state.get("auto_boot_enabled", True):
        return []

    eligible_by_acc = {g["accelerator"]: g for g in (state.get("eligible_specs") or [])}
    enabled = state.get("enabled_accelerators") or []
    drive_models = state.get("drive_models") or []

    # Avoid duplicating a standby card if a real online worker of that GPU class is already connected
    live_classes = {
        (w.get("gpu_class") or "").lower()
        for w in real_workers
        if w.get("status") != "offline" and w.get("provider") not in ("modal", "colab_auto")
    }
    live_names = " ".join(
        (w.get("gpu_name") or "").upper()
        for w in real_workers
        if w.get("status") != "offline" and w.get("provider") not in ("modal", "colab_auto")
    )

    virtual: list[dict[str, Any]] = []
    persisted_boot = state.get("boot_status") or {}
    for acc in enabled:
        spec = eligible_by_acc.get(acc)
        if not spec:
            continue
        cls_key = str(spec.get("gpu_class") or "").lower()
        if cls_key in live_classes or acc in live_names:
            continue

        booting = _BOOTING_ACCELS.get(acc)
        last_boot = persisted_boot.get(acc) or {}
        if booting:
            status = "loading"
            msg = booting.get("stage") or f"正在启动云端显卡 {spec['gpu_name']}..."
            boot_info = {
                "state": booting.get("state") or "booting",
                "progress": int(booting.get("progress") or 10),
                "step_index": int(booting.get("step_index") or 1),
                "started_ts": booting.get("started_ts"),
                "log_tail": booting.get("log_tail") or "",
                "error": booting.get("error"),
            }
        elif last_boot.get("state") == "failed" and last_boot.get("error"):
            client_err = _friendly_client_error(str(last_boot["error"]), acc)
            status = "error"
            msg = client_err
            boot_info = {
                "state": "failed",
                "progress": int(last_boot.get("progress") or 0),
                "step_index": int(last_boot.get("step_index") or 1),
                "started_ts": last_boot.get("started_ts"),
                "log_tail": last_boot.get("log_tail") or "",
                "error": client_err,
            }
        else:
            status = "standby"
            msg = "当前未开机（零消耗）· 提交任务或点击预热自动唤醒"
            boot_info = None

        virtual.append(
            {
                "worker_id": f"colab-auto-{acc}",
                "name": f"云端弹性节点 · {acc}",
                "provider": "colab_auto",
                "gpu_name": spec["gpu_name"],
                "gpu_class": spec["gpu_class"],
                "vram_total_mb": spec["vram_total_mb"],
                "vram_used_mb": 0,
                "ram_total_mb": spec["ram_total_mb"],
                "drive_free_gb": None,
                "loaded_model_id": None,
                "installed_models": drive_models,
                "supported_tasks": spec.get("supported_tasks") or ["t2i", "i2i", "t2v", "i2v"],
                "status": status,
                "status_message": msg,
                "boot_info": boot_info,
                "current_job_id": None,
                "seconds_since_heartbeat": 0,
                "created_at": state.get("last_synced_at") or utc_now_iso(),
            }
        )
    return virtual


def pick_best_colab_accelerator(model_id: str, requested_worker_id: str | None = None) -> str | None:
    """Choose the best enabled Colab API GPU for a given model/request."""
    if not load_oauth_creds():
        return None
    state = load_colab_api_state()
    if not state.get("auto_boot_enabled", True):
        return None

    enabled = list(state.get("enabled_accelerators") or [])
    if not enabled:
        return None

    if requested_worker_id and is_colab_auto_worker_id(requested_worker_id):
        req_acc = accel_from_auto_worker_id(requested_worker_id)
        if req_acc in enabled:
            return req_acc

    from .catalog import MODEL_MAP

    model = MODEL_MAP.get(model_id) or {}
    min_vram = int(model.get("min_vram_gb") or 24)

    # Prefer default accelerator if it meets model VRAM requirement
    default_acc = str(state.get("default_accelerator") or "L4").upper()
    eligible_by_acc = {g["accelerator"]: g for g in (state.get("eligible_specs") or [])}

    def _vram_gb(acc: str) -> float:
        spec = eligible_by_acc.get(acc) or ACCEL_META.get(acc) or {}
        return float(spec.get("vram_total_mb") or 24576) / 1024.0

    if default_acc in enabled and _vram_gb(default_acc) >= min_vram:
        return default_acc

    # Otherwise pick the cheapest enabled GPU meeting min_vram
    candidates = [a for a in enabled if _vram_gb(a) >= min_vram]
    if candidates:
        candidates.sort(key=lambda a: (ACCEL_META.get(a, {}).get("est_cu_hr", 50.0), _vram_gb(a)))
        return candidates[0]

    return default_acc if default_acc in enabled else enabled[0]


async def _wait_operation(op: dict[str, Any], timeout: float = 210.0) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while not op.get("done"):
        rem = deadline - time.monotonic()
        if rem <= 0:
            raise TimeoutError(f"等待 Colab 运行时分配超时 ({timeout}s)")
        op_name = op.get("name")
        if not op_name:
            break
        wait_s = max(2, int(min(25, rem)))
        try:
            op = await _colab_request(
                "GET",
                f"{COLAB_V1_BASE}/{op_name}:wait",
                params={"timeout": f"{wait_s}s"},
                timeout=wait_s + 15.0,
            )
        except Exception:
            try:
                op = await _colab_request("GET", f"{COLAB_API_BASE}/{op_name}", timeout=20.0)
            except Exception:
                op = await _colab_request("GET", f"{COLAB_V1_BASE}/{op_name}", timeout=20.0)
            if not op.get("done"):
                await asyncio.sleep(2.5)
    if op.get("error"):
        raise RuntimeError(f"Colab 分配运行时失败：{op['error']}")
    return op.get("response") or op


def _build_headless_bootstrap_code(
    *,
    control_plane_url: str,
    worker_token: str,
    worker_name: str,
    runtime_name: str,
    quantize_8bit: bool,
    preload_model: str | None = None,
) -> str:
    """Python code executed inside the newly provisioned Colab Jupyter kernel."""
    cfg = {
        "control_plane_url": control_plane_url.rstrip("/"),
        "worker_token": worker_token,
        "worker_name": worker_name,
        "runtime_name": runtime_name,
        "quantize_8bit": bool(quantize_8bit),
        "preload_model": preload_model or "",
    }
    cfg_json = json.dumps(cfg, ensure_ascii=False)
    return f"""
import importlib, importlib.metadata, json, os, shutil, subprocess, sys, time, traceback
from pathlib import Path

CFG = json.loads({cfg_json!r})
WORKER_DIR = Path("/content/prism_worker")
WORKER_DIR.mkdir(parents=True, exist_ok=True)
LOG_PATH = WORKER_DIR / "worker.log"

log_f = open(LOG_PATH, "w", buffering=1, encoding="utf-8")
sys.stdout = log_f
sys.stderr = log_f

def say(msg):
    print(f"[PrismBoot {{time.strftime('%H:%M:%S')}}] {{msg}}", flush=True)

def _ver_tuple(pkg):
    try:
        v = importlib.metadata.version(pkg)
        parts = []
        for tok in v.split(".")[:3]:
            digits = "".join(ch for ch in tok if ch.isdigit())
            parts.append(int(digits) if digits else 0)
        return tuple(parts)
    except Exception:
        return (0, 0, 0)

def _fast_install(pkgs):
    if not pkgs:
        return
    uv_bin = shutil.which("uv")
    if uv_bin:
        cmd = [uv_bin, "pip", "install", "--system", "--quiet", *pkgs]
    else:
        cmd = [sys.executable, "-m", "pip", "install", "-q", *pkgs]
    subprocess.check_call(cmd)

try:
    os.environ["PRISM_HEADLESS_MODE"] = "1"
    os.environ["PRISM_COLAB_RUNTIME_NAME"] = CFG["runtime_name"]
    os.environ["PRISM_CONTROL_PLANE_URL"] = CFG["control_plane_url"]
    os.environ["PRISM_WORKER_TOKEN"] = CFG["worker_token"]
    os.environ["HF_XET_HIGH_PERFORMANCE"] = "1"
    os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "1"

    say("开始配置极速无头 GPU 推理环境 (uv + hf_xet)...")
    needed = []
    if _ver_tuple("huggingface_hub") < (1, 0, 0):
        needed.append("huggingface_hub>=1.0")
    if _ver_tuple("hf_xet") == (0, 0, 0):
        needed.append("hf_xet")
    if _ver_tuple("transformers") < (5, 17, 0):
        needed.append("transformers>=5.17")
    if _ver_tuple("accelerate") < (1, 1, 0):
        needed.append("accelerate>=1.1.0")
    if _ver_tuple("safetensors") < (0, 8, 0):
        needed.append("safetensors>=0.8.0")
    if _ver_tuple("bitsandbytes") < (0, 45, 0):
        needed.append("bitsandbytes>=0.45.0")
    if _ver_tuple("torchao") < (0, 15, 0):
        needed.append("torchao>=0.15.0")
    if _ver_tuple("av") == (0, 0, 0):
        needed.append("av")
    for p in ("pillow", "psutil", "requests", "sentencepiece", "protobuf"):
        if _ver_tuple(p) == (0, 0, 0):
            needed.append(p)

    need_diff = False
    try:
        import diffusers
        if (
            not hasattr(diffusers, "QwenImage21Pipeline")
            or not hasattr(diffusers, "MiniMaxH3Transformer3DModel")
            or not hasattr(diffusers, "ComponentsManager")
        ):
            need_diff = True
    except Exception:
        need_diff = True
    if need_diff:
        needed.append("git+https://github.com/huggingface/diffusers.git")

    if needed:
        say(f"正在通过极速安装器补齐 {{len(needed)}} 项增量依赖 (含 hf_xet / bitsandbytes / diffusers)...")
        _fast_install(needed)
    else:
        say("基础推理依赖已全部就绪，跳过安装！")

    import requests
    worker_file = WORKER_DIR / "colab_worker.py"
    say(f"从中台拉取最新 colab_worker.py -> {{CFG['control_plane_url']}}")
    r = requests.get(
        f"{{CFG['control_plane_url']}}/api/worker/colab-script",
        headers={{"X-Worker-Token": CFG["worker_token"]}},
        timeout=30,
    )
    r.raise_for_status()
    worker_file.write_bytes(r.content)

    if str(WORKER_DIR) not in sys.path:
        sys.path.insert(0, str(WORKER_DIR))
    import colab_worker
    importlib.reload(colab_worker)

    say(f"启动 PrismColabWorker ({{CFG['worker_name']}}, 8bit={{CFG['quantize_8bit']}})...")
    colab_worker.start_colab_worker(
        control_plane_url=CFG["control_plane_url"],
        worker_token=CFG["worker_token"],
        worker_name=CFG["worker_name"],
        preload_model=CFG["preload_model"] or None,
        quantize_8bit=CFG["quantize_8bit"],
    )
except Exception:
    traceback.print_exc()
    sys.stdout.flush()
    raise
""".strip()


async def _launch_code_on_runtime(conn_url: str, proxy_token: str, code: str) -> str:
    """Create a Jupyter kernel on the Colab runtime, submit execute_request over IPv4 WebSocket, verify busy & no immediate error."""
    base = conn_url.rstrip("/")
    headers = {PROXY_HEADER: proxy_token}
    ws_headers = {
        PROXY_HEADER: proxy_token,
        "Origin": base,
        "X-Colab-Client-Agent": "vscode",
    }

    async with httpx.AsyncClient(timeout=45.0) as client:
        kr = await client.post(f"{base}/api/kernels", headers=headers, json={})
        if kr.status_code >= 400:
            raise RuntimeError(f"创建 Colab Jupyter 内核失败 ({kr.status_code}): {kr.text[:300]}")
        kernel_id = kr.json()["id"]

    session_id = uuid.uuid4().hex
    msg_id = uuid.uuid4().hex
    u = urllib.parse.urlsplit(base)
    ws_scheme = "wss" if u.scheme == "https" else "ws"
    ws_path = f"{u.path.rstrip('/')}/api/kernels/{kernel_id}/channels"
    ws_url = urllib.parse.urlunsplit(
        (ws_scheme, u.netloc, ws_path, urllib.parse.urlencode({"session_id": session_id}), "")
    )

    execute_msg = {
        "channel": "shell",
        "header": {
            "msg_id": msg_id,
            "username": "prism-studio",
            "session": session_id,
            "date": dt.datetime.now(dt.timezone.utc).isoformat(),
            "msg_type": "execute_request",
            "version": "5.3",
        },
        "parent_header": {},
        "metadata": {},
        "content": {
            "code": code,
            "silent": False,
            "store_history": False,
            "user_expressions": {},
            "allow_stdin": False,
            "stop_on_error": True,
        },
    }

    ssl_ctx = ssl.create_default_context() if ws_scheme == "wss" else None
    connect_kwargs: dict[str, Any] = {
        "open_timeout": 20,
        "close_timeout": 5,
        "family": socket.AF_INET,
    }
    if ssl_ctx is not None:
        connect_kwargs["ssl"] = ssl_ctx

    try:
        ws_cm = websockets.connect(ws_url, additional_headers=ws_headers, **connect_kwargs)
    except TypeError:
        connect_kwargs.pop("family", None)
        ws_cm = websockets.connect(ws_url, extra_headers=ws_headers, **connect_kwargs)

    confirmed_busy = False
    async with ws_cm as ws:
        await ws.send(json.dumps(execute_msg))
        deadline = time.monotonic() + 20.0
        busy_at: float | None = None
        while time.monotonic() < deadline:
            wait_sec = 1.5 if confirmed_busy else 4.0
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=wait_sec)
            except asyncio.TimeoutError:
                if confirmed_busy:
                    # Stayed busy for 1.5s without immediate syntax/runtime error — healthy!
                    break
                continue
            try:
                frame = json.loads(raw) if isinstance(raw, (str, bytes)) else {}
            except Exception:
                continue
            parent_id = (frame.get("parent_header") or {}).get("msg_id")
            mtype = (frame.get("header") or {}).get("msg_type")
            content = frame.get("content") or {}
            if parent_id == msg_id:
                if mtype == "status" and content.get("execution_state") == "busy":
                    confirmed_busy = True
                    busy_at = time.monotonic()
                elif mtype == "error":
                    raise RuntimeError(f"远端内核启动报错：{content.get('ename')}: {content.get('evalue')}")
                elif mtype == "status" and content.get("execution_state") == "idle" and confirmed_busy:
                    raise RuntimeError("远端内核启动脚本意外提前退出（可能存在依赖或语法异常）")
            if confirmed_busy and busy_at and (time.monotonic() - busy_at) >= 1.8:
                break

    if not confirmed_busy:
        raise RuntimeError("向远端 Jupyter 内核下发启动指令超时（未收到执行确认）")

    return kernel_id


def _update_queued_jobs_stage(text: str, progress: int | None = None) -> None:
    try:
        for job in list_jobs(limit=15):
            if job["status"] == "queued" and not job.get("is_demo"):
                fields: dict[str, Any] = {"stage_text": text}
                if progress is not None:
                    fields["progress"] = progress
                update_job(job["job_id"], **fields)
    except Exception:
        pass


def _save_boot_status(acc: str, entry: dict[str, Any]) -> None:
    st = load_colab_api_state()
    bs = dict(st.get("boot_status") or {})
    bs[acc] = {**entry, "updated_at": utc_now_iso()}
    save_colab_api_state({"boot_status": bs})


def _sanitize_client_log_line(line: str) -> str:
    """Keep real boot progress informative for clients while stripping internal URLs/Colab names."""
    clean = line.strip()
    if "->" in clean and "http" in clean:
        clean = clean.split("->", 1)[0].strip()
    clean = (
        clean.replace("colab_worker.py", "推理节点程序")
        .replace("PrismColabWorker", "云端算力节点")
        .replace("Colab", "云端")
        .replace("colab", "云端")
    )
    return clean[-100:]


def _friendly_client_error(raw_err: str, acc: str) -> str:
    """Translate raw Google/Colab RPC errors into clean client-facing Chinese without exposing internal provider names."""
    low = (raw_err or "").lower()
    if "too_many_active_runtimes" in low or "maximum concurrent" in low:
        return f"当前账号同时仅支持 1 张活跃显卡，且旧显卡上仍有运行中任务；请先取消旧任务或等待完成后再切换至 {acc}。"
    if "no_runtimes" in low or "resource_exhausted" in low or "quota" in low:
        alt = "L4" if acc.upper() != "L4" else "A100"
        return f"当前 {acc} 云端显卡库存暂时紧张（资源满载），建议切换至 {alt} 显卡，或稍后点击重试。"
    if "invalid_grant" in low or "oauth" in low or "token" in low or "unauthorized" in low or "401" in low:
        return "云端算力授权凭证需要刷新，请联系管理员在后台重新授权。"
    if "timeout" in low or "超时" in raw_err:
        return f"云端 {acc} 显卡启动响应超时，请点击「重试开机」或切换其他档位显卡。"
    if "不支持分配" in raw_err:
        return f"当前算力池暂不支持 {acc} 档位，请切换其他可用显卡。"
    return f"云端 {acc} 显卡启动遇到临时异常，请点击「重试开机」或切换其他档位显卡。"


def _runtime_has_live_uncancelled_job(worker_id: str | None) -> bool:
    """Return True only when the worker is freshly alive AND executing an uncancelled active job."""
    if not worker_id:
        return False
    workers = {w["worker_id"]: w for w in list_workers()}
    w = workers.get(worker_id)
    if not w or w.get("status") == "offline":
        return False
    cur_jid = w.get("current_job_id")
    if not cur_jid:
        return False
    for j in list_jobs(limit=50):
        if j.get("job_id") == cur_jid:
            return j.get("status") in ("claimed", "loading_model", "running", "uploading")
    return False


async def _try_allocate_colab_runtime(
    acc: str,
    spec_entry: dict[str, Any],
    set_stage_fn,
) -> dict[str, Any]:
    """Try all eligible memory shapes (HIGHMEM -> STANDARD) for the requested accelerator."""
    candidate_keys = list(spec_entry.get("all_keys") or [spec_entry["key"]])
    last_alloc_exc: Exception | None = None
    rt_obj: dict[str, Any] | None = None
    for idx, rspec_key in enumerate(candidate_keys):
        shape_cn = "高内存" if rspec_key.get("shape") == "SHAPE_HIGHMEM" else "标准内存"
        if idx == 0:
            set_stage_fn(f"步骤 1/4 · 正在分配 {spec_entry['gpu_name']}（{shape_cn}，通常需 15–45 秒）...", 14, 1, "allocating")
        else:
            set_stage_fn(f"步骤 1/4 · {acc} 高内存库存紧张，自动切换申请 {shape_cn} 规格...", 16, 1, "allocating")
        try:
            op = await _colab_request(
                "POST",
                f"{COLAB_API_BASE}/runtimes",
                params={"requestId": str(uuid.uuid4())},
                json_body={"runtimeSpec": rspec_key},
                timeout=45.0,
            )
            rt_obj = await _wait_operation(op, timeout=210.0)
            last_alloc_exc = None
            break
        except Exception as alloc_exc:
            last_alloc_exc = alloc_exc
            err_l = str(alloc_exc).lower()
            # On concurrency cap, do not bother retrying another shape before closing old runtime
            if "too_many_active_runtimes" in err_l or "maximum concurrent" in err_l:
                raise
            if "no_runtimes" not in err_l and "resource_exhausted" not in err_l:
                raise
    if last_alloc_exc is not None or rt_obj is None:
        raise last_alloc_exc or RuntimeError(f"无法分配 {acc} 实例")
    return rt_obj


async def start_colab_runtime(
    accelerator: str = "L4",
    *,
    preload_model: str | None = None,
    triggered_by: str = "admin",
) -> dict[str, Any]:
    """Provision (or reuse) a headless Colab GPU runtime via official API and launch PrismColabWorker."""
    acc = accelerator.upper()
    started_ts = time.time()
    async with _BOOT_LOCK:
        if acc in _BOOTING_ACCELS:
            return {"status": "already_booting", "accelerator": acc, **_BOOTING_ACCELS[acc]}

        _BOOTING_ACCELS[acc] = {
            "state": "allocating",
            "stage": f"步骤 1/4 · 正在向云端申请 {acc} 显卡实例...",
            "progress": 8,
            "step_index": 1,
            "started_at": utc_now_iso(),
            "started_ts": started_ts,
            "runtime_name": None,
            "log_tail": "",
            "error": None,
        }
        _save_boot_status(acc, _BOOTING_ACCELS[acc])

    def _set_stage(stage: str, pct: int, step_index: int = 1, state_name: str = "allocating", log_tail: str | None = None) -> None:
        if acc in _BOOTING_ACCELS:
            _BOOTING_ACCELS[acc]["state"] = state_name
            _BOOTING_ACCELS[acc]["stage"] = stage
            _BOOTING_ACCELS[acc]["progress"] = pct
            _BOOTING_ACCELS[acc]["step_index"] = step_index
            if log_tail is not None:
                _BOOTING_ACCELS[acc]["log_tail"] = log_tail
            _save_boot_status(acc, _BOOTING_ACCELS[acc])
        _update_queued_jobs_stage(stage, pct)

    try:
        state = await sync_colab_api_state()
        eligible_specs = state.get("eligible_specs") or []
        spec_entry = next((g for g in eligible_specs if g["accelerator"] == acc), None)
        if not spec_entry:
            avail = ", ".join(g["accelerator"] for g in eligible_specs) or "无"
            raise RuntimeError(f"当前账号不支持分配 {acc} 显卡（可用：{avail}）")

        # 1. Reuse existing active runtime of same accelerator if already alive
        existing_rts = (await _colab_request("GET", f"{COLAB_API_BASE}/runtimes")).get("runtimes") or []
        rt_obj = next(
            (
                rt
                for rt in existing_rts
                if str((rt.get("runtimeSpec") or {}).get("accelerator") or "").upper() == acc
            ),
            None,
        )

        if rt_obj:
            rname = rt_obj["name"]
            _set_stage(f"步骤 1/4 · 检测到已有 {acc} 实例，正在刷新连接通道...", 18, 1, "allocating")
            rt_obj = await _colab_request("GET", f"{COLAB_API_BASE}/{rname}")
        else:
            try:
                rt_obj = await _try_allocate_colab_runtime(acc, spec_entry, _set_stage)
            except Exception as alloc_exc:
                err_l = str(alloc_exc).lower()
                if "too_many_active_runtimes" not in err_l and "maximum concurrent" not in err_l:
                    raise

                # Seamless GPU switching: Colab Pro often caps concurrent GPUs to 1.
                # If another GPU runtime (e.g. L4) is active and has NO live uncancelled job, auto-stop it and retry!
                live_rts = (await _colab_request("GET", f"{COLAB_API_BASE}/runtimes")).get("runtimes") or []
                other_rts = [
                    rt for rt in live_rts
                    if str((rt.get("runtimeSpec") or {}).get("accelerator") or "").upper() != acc
                ]
                if not other_rts:
                    raise

                rmap = load_colab_api_state().get("runtime_worker_map") or {}
                busy_others: list[str] = []
                stoppable_others: list[tuple[str, str]] = []
                for ort in other_rts:
                    oname = ort.get("name") or ""
                    oacc = str((ort.get("runtimeSpec") or {}).get("accelerator") or "GPU").upper()
                    owid = (rmap.get(oname) or {}).get("worker_id")
                    if _runtime_has_live_uncancelled_job(owid):
                        busy_others.append(oacc)
                    else:
                        stoppable_others.append((oname, oacc))

                if not stoppable_others:
                    busy_lbl = "/".join(sorted(set(busy_others))) or "旧显卡"
                    raise RuntimeError(
                        f"TOO_MANY_ACTIVE_RUNTIMES: 当前已有 {busy_lbl} 正在执行任务，请先取消旧任务后再切换至 {acc}"
                    )

                closed_labels = "/".join(sorted({oacc for _, oacc in stoppable_others}))
                _set_stage(
                    f"步骤 1/4 · 账号同时仅支持 1 张卡，正在自动关闭闲置的 {closed_labels} 实例并切换至 {acc}...",
                    12,
                    1,
                    "allocating",
                )
                for oname, _ in stoppable_others:
                    await stop_colab_runtime(oname)
                await asyncio.sleep(2.5)
                rt_obj = await _try_allocate_colab_runtime(acc, spec_entry, _set_stage)

            rname = rt_obj.get("name") or ""
            if rname and not (rt_obj.get("connectionInfo") or {}).get("url"):
                rt_obj = await _colab_request("GET", f"{COLAB_API_BASE}/{rname}")

        rname = rt_obj.get("name") or ""
        conn = rt_obj.get("connectionInfo") or {}
        conn_url = conn.get("url")
        proxy_token = conn.get("token")
        if not conn_url or not proxy_token:
            raise RuntimeError("云端显卡已分配，但未返回有效连接凭证")

        _BOOTING_ACCELS[acc]["runtime_name"] = rname
        _set_stage(f"步骤 2/4 · {spec_entry['gpu_name']} 已开机，正在连接远端内核并安装 8-bit 加速依赖...", 28, 2, "installing")

        worker_name = f"云端-{acc}-自动节点"
        code = _build_headless_bootstrap_code(
            control_plane_url=_default_control_plane_url(),
            worker_token=WORKER_TOKEN,
            worker_name=worker_name,
            runtime_name=rname,
            quantize_8bit=bool(state.get("quantize_8bit", True)),
            preload_model=preload_model,
        )
        kernel_id = await _launch_code_on_runtime(conn_url, proxy_token, code)

        now_ts = time.time()
        cur_state = load_colab_api_state()
        rmap = dict(cur_state.get("runtime_worker_map") or {})
        rmap[rname] = {
            "runtime_name": rname,
            "accelerator": acc,
            "worker_name": worker_name,
            "worker_id": None,
            "kernel_id": kernel_id,
            "started_at": utc_now_iso(),
            "started_ts": now_ts,
            "last_activity_ts": now_ts,
            "triggered_by": triggered_by,
            "boot_state": "installing",
            "boot_message": "远端内核已启动，正在安装 bitsandbytes / diffusers...",
        }
        save_colab_api_state({"runtime_worker_map": rmap})
        await sync_colab_api_state()

        # Poll up to 4.5 minutes for remote worker to finish pip install & register online
        deadline = time.monotonic() + 270.0
        registered_wid: str | None = None
        last_log_seen = ""
        while time.monotonic() < deadline:
            await asyncio.sleep(3.0)
            boot_cur = _BOOTING_ACCELS.get(acc)
            if not boot_cur or boot_cur.get("runtime_name") != rname:
                # This runtime was intentionally stopped/replaced (e.g. swapped to another GPU)
                return {"ok": False, "aborted": True, "runtime_name": rname, "accelerator": acc}
            workers = list_workers()
            matched = next(
                (
                    w
                    for w in workers
                    if w["status"] != "offline"
                    and (w["name"] == worker_name or acc in (w.get("gpu_name") or "").upper())
                ),
                None,
            )
            if matched:
                registered_wid = matched["worker_id"]
                break

            # Read real-time /content/prism_worker/worker.log over Jupyter Contents API
            try:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    lr = await client.get(
                        f"{conn_url.rstrip('/')}/api/contents/content/prism_worker/worker.log",
                        params={"format": "text"},
                        headers={PROXY_HEADER: proxy_token},
                    )
                    if lr.status_code == 200:
                        txt = str(lr.json().get("content") or "").strip()
                        lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
                        if lines:
                            last_ln = lines[-1]
                            last_log_seen = _sanitize_client_log_line(last_ln)
                            if "traceback" in txt.lower() or "calledprocesserror" in txt.lower():
                                err_ln = lines[-1][-180:]
                                raise RuntimeError(f"远端安装/启动失败：{err_ln}")
                            if "启动 prismcolabworker" in last_ln.lower() or "注册成功" in last_ln:
                                _set_stage("步骤 3/4 · 依赖安装完毕，正在向中台注册显卡上线...", 85, 3, "registering", last_log_seen)
                            elif "拉取最新" in last_ln:
                                _set_stage("步骤 3/4 · 正在同步推理节点脚本并准备上线...", 72, 3, "registering", last_log_seen)
                            elif "diffusers" in last_ln.lower():
                                _set_stage("步骤 2/4 · 正在安装最新版 diffusers 推理引擎...", 54, 2, "installing", last_log_seen)
                            elif "基础依赖" in last_ln or "pip" in last_ln.lower():
                                _set_stage("步骤 2/4 · 正在安装 8-bit 量化与加速依赖 (约 1 分钟)...", 38, 2, "installing", last_log_seen)
                            else:
                                _set_stage(f"步骤 2/4 · {last_log_seen}", max(34, _BOOTING_ACCELS[acc]["progress"]), 2, "installing", last_log_seen)
            except RuntimeError:
                raise
            except Exception:
                pass

        if not registered_wid:
            raise RuntimeError(
                f"显卡已开机但等待节点上线超时（最后日志：{last_log_seen or '未收到注册心跳'}），请在后台查看启动日志或重启实例。"
            )

        cur_state = load_colab_api_state()
        rmap = dict(cur_state.get("runtime_worker_map") or {})
        if rname in rmap:
            rmap[rname]["worker_id"] = registered_wid
            rmap[rname]["last_activity_ts"] = time.time()
            rmap[rname]["boot_state"] = "online"
            rmap[rname]["boot_message"] = "算力节点已成功上线"
            save_colab_api_state({"runtime_worker_map": rmap})

        _set_stage(f"步骤 4/4 · {spec_entry['gpu_name']} 已成功挂上！正在接单准备模型...", 100, 4, "online", last_log_seen)
        return {
            "ok": True,
            "runtime_name": rname,
            "accelerator": acc,
            "kernel_id": kernel_id,
            "worker_id": registered_wid,
        }
    except Exception as exc:
        boot_cur = _BOOTING_ACCELS.get(acc)
        if boot_cur and boot_cur.get("started_ts") == started_ts:
            err_msg = str(exc)
            client_msg = _friendly_client_error(err_msg, acc)
            fail_entry = {
                "state": "failed",
                "stage": client_msg,
                "progress": boot_cur.get("progress", 0),
                "step_index": boot_cur.get("step_index", 1),
                "started_ts": started_ts,
                "log_tail": boot_cur.get("log_tail", ""),
                "error": err_msg,
            }
            _save_boot_status(acc, fail_entry)
            save_colab_api_state({"last_error": err_msg})
            _update_queued_jobs_stage(client_msg)
        raise
    finally:
        if _BOOTING_ACCELS.get(acc, {}).get("started_ts") == started_ts:
            _BOOTING_ACCELS.pop(acc, None)


async def stop_colab_runtime(runtime_name: str) -> dict[str, Any]:
    rname = runtime_name if runtime_name.startswith("runtimes/") else f"runtimes/{runtime_name}"
    await _colab_request(
        "DELETE",
        f"{COLAB_API_BASE}/{rname}",
        params={"allowMissing": "true"},
        timeout=30.0,
    )
    state = load_colab_api_state()
    rmap = dict(state.get("runtime_worker_map") or {})
    meta = rmap.pop(rname, None)

    # Clear any stale booting/progress card for the stopped accelerator immediately
    stopped_accs: set[str] = set()
    if meta and meta.get("accelerator"):
        stopped_accs.add(str(meta["accelerator"]).upper())
    for k_acc, binfo in list(_BOOTING_ACCELS.items()):
        if binfo.get("runtime_name") == rname:
            stopped_accs.add(k_acc.upper())
    bs = dict(state.get("boot_status") or {})
    for k_acc, binfo in list(bs.items()):
        if isinstance(binfo, dict) and binfo.get("runtime_name") == rname:
            stopped_accs.add(k_acc.upper())
    for k_acc in stopped_accs:
        _BOOTING_ACCELS.pop(k_acc, None)
        bs.pop(k_acc, None)

    save_colab_api_state({"runtime_worker_map": rmap, "boot_status": bs})
    if meta and meta.get("worker_id"):
        old_wid = meta["worker_id"]
        try:
            remove_worker(old_wid)
        except Exception:
            pass
        # Release any queued jobs that were pinned to this stopped worker so the newly booted GPU can claim them!
        try:
            for job in list_jobs(limit=40):
                if job.get("status") == "queued" and job.get("target_worker_id") == old_wid:
                    update_job(job["job_id"], target_worker_id=None)
        except Exception:
            pass
    await sync_colab_api_state()
    return {"ok": True, "deleted": rname}


async def fetch_runtime_boot_log(runtime_name: str, tail_chars: int = 3500) -> str:
    rname = runtime_name if runtime_name.startswith("runtimes/") else f"runtimes/{runtime_name}"
    rt = await _colab_request("GET", f"{COLAB_API_BASE}/{rname}", timeout=20.0)
    conn = rt.get("connectionInfo") or {}
    if not conn.get("url") or not conn.get("token"):
        return "暂无可用连接信息"
    async with httpx.AsyncClient(timeout=15.0) as client:
        r = await client.get(
            f"{conn['url'].rstrip('/')}/api/contents/content/prism_worker/worker.log",
            params={"format": "text"},
            headers={PROXY_HEADER: conn["token"]},
        )
        if r.status_code == 404:
            return "日志文件尚未生成（可能仍在初始化）"
        if r.status_code >= 400:
            return f"读取日志失败 ({r.status_code})"
        txt = str(r.json().get("content") or "")
        return txt[-tail_chars:]


def touch_colab_activity(worker_id: str | None = None, worker_name: str | None = None) -> None:
    """Refresh idle timer (and auto-link worker_id) whenever any job or worker activity happens."""
    state = load_colab_api_state()
    rmap = state.get("runtime_worker_map") or {}
    if not rmap:
        return
    now_ts = time.time()
    changed = False
    for rname, meta in rmap.items():
        # Auto-bind worker_id if a runtime was started without capturing it yet
        if worker_id and not meta.get("worker_id"):
            if worker_name and meta.get("worker_name") == worker_name:
                meta["worker_id"] = worker_id
                changed = True
            elif len(rmap) == 1:
                meta["worker_id"] = worker_id
                changed = True

        if worker_id is None or meta.get("worker_id") == worker_id or (worker_name and meta.get("worker_name") == worker_name):
            meta["last_activity_ts"] = now_ts
            changed = True
    if changed:
        save_colab_api_state({"runtime_worker_map": rmap})


def _parse_iso_ts(val: str | None) -> float:
    if not val:
        return 0.0
    try:
        return dt.datetime.fromisoformat(val.replace("Z", "+00:00")).timestamp()
    except Exception:
        return 0.0


def _reap_orphaned_running_jobs() -> None:
    """Fail jobs stuck in active state when their assigned GPU worker has gone offline."""
    try:
        workers = {w["worker_id"]: w for w in list_workers()}
        for job in list_jobs(limit=30):
            if job.get("is_demo"):
                continue
            if job["status"] not in ("claimed", "loading_model", "running", "uploading"):
                continue
            awid = job.get("assigned_worker_id")
            if not awid or awid.startswith("modal-"):
                continue
            w = workers.get(awid)
            if w is None or w["status"] == "offline":
                update_job(
                    job["job_id"],
                    status="failed",
                    stage_text="云端显卡连接已断开",
                    error_message="执行该任务的云端显卡已断开连接（可能被平台回收或休眠），请重新提交任务以自动唤醒新显卡。",
                    finished_at=utc_now_iso(),
                )
    except Exception:
        pass


async def idle_shutdown_watchdog_loop() -> None:
    """Background daemon on control plane: reap orphaned jobs and safely auto-delete truly idle Colab API runtimes."""
    while True:
        try:
            await asyncio.sleep(30.0)
            _reap_orphaned_running_jobs()

            if not load_oauth_creds():
                continue
            state = load_colab_api_state()
            idle_limit_min = int(state.get("idle_shutdown_minutes") or 0)
            if idle_limit_min <= 0:
                continue
            rmap = dict(state.get("runtime_worker_map") or {})
            if not rmap:
                continue

            # Check active jobs AND recently completed jobs (never kill right after a job finishes!)
            jobs = list_jobs(limit=25)
            has_active_job = any(
                j["status"] in ("queued", "claimed", "loading_model", "running", "uploading") and not j.get("is_demo")
                for j in jobs
            )
            latest_job_ts = max(
                (
                    max(_parse_iso_ts(j.get("finished_at")), _parse_iso_ts(j.get("started_at")), _parse_iso_ts(j.get("created_at")))
                    for j in jobs
                    if not j.get("is_demo")
                ),
                default=0.0,
            )

            workers = list_workers()
            busy_worker_ids = {
                w["worker_id"]
                for w in workers
                if w["status"] in ("busy", "loading") or w.get("current_job_id")
            }

            now_ts = time.time()
            if has_active_job or busy_worker_ids:
                touch_colab_activity(None)
                continue

            for rname, meta in list(rmap.items()):
                if meta.get("accelerator") in _BOOTING_ACCELS:
                    continue
                last_act = max(
                    float(meta.get("last_activity_ts") or 0.0),
                    float(meta.get("started_ts") or 0.0),
                    latest_job_ts,
                )
                if last_act <= 0:
                    continue
                if (now_ts - last_act) >= idle_limit_min * 60:
                    try:
                        await stop_colab_runtime(rname)
                    except Exception:
                        pass
        except asyncio.CancelledError:
            break
        except Exception:
            await asyncio.sleep(15.0)
