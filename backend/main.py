from __future__ import annotations

import asyncio
import datetime as dt
import os
import secrets
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import (
    BackgroundTasks,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .catalog import (
    GPU_TIERS,
    IMAGE_RESOLUTIONS,
    MEDIA_PRESETS,
    MODEL_MAP,
    VIDEO_RESOLUTIONS,
    get_drive_storage_summary,
    get_enriched_models,
)
from .config import (
    ADMIN_PIN,
    DRIVE_ACCOUNT_EMAIL,
    FRONTEND_DIST_DIR,
    STUDIO_OUTPUTS_DIR,
    WORKER_TOKEN,
    get_public_url,
)
from .db import (
    claim_next_command_for_worker,
    claim_next_job_for_worker,
    create_access_link,
    create_command,
    create_job,
    delete_access_link,
    delete_asset_record,
    get_access_link_by_id,
    get_access_link_by_token,
    get_asset,
    get_job,
    get_setting,
    get_worker,
    init_db,
    list_access_links,
    list_assets,
    list_commands,
    list_jobs,
    list_workers,
    purge_workspace_records,
    remove_worker,
    set_setting,
    toggle_asset_favorite,
    touch_access_link_usage,
    update_access_link,
    update_command,
    update_job,
    upsert_worker,
    utc_now_iso,
)
from .colab_api_manager import (
    fetch_runtime_boot_log,
    get_colab_api_summary,
    get_fresh_access_token,
    get_virtual_colab_auto_workers,
    idle_shutdown_watchdog_loop,
    is_colab_auto_worker_id,
    load_colab_api_state,
    load_oauth_creds,
    pick_best_colab_accelerator,
    save_colab_api_state,
    save_oauth_creds,
    start_colab_runtime,
    stop_colab_runtime,
    sync_colab_api_state,
    touch_colab_activity,
)
from .modal_bridge import (
    MODAL_GPU_CATALOG,
    get_modal_status_summary,
    get_virtual_modal_workers,
    is_modal_worker_id,
    load_modal_state,
    pick_best_modal_worker,
    probe_modal_deployment_sync,
    run_modal_command_async,
    run_modal_job_async,
    save_modal_state,
)
from .simulator import run_demo_job
from .storage import save_studio_output, save_uploaded_reference, scan_drive_gallery

app = FastAPI(title="Prism Studio Control Plane", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("startup")
async def _startup() -> None:
    init_db()
    threading.Thread(target=scan_drive_gallery, daemon=True).start()
    asyncio.create_task(idle_shutdown_watchdog_loop())
    if load_oauth_creds():
        asyncio.create_task(sync_colab_api_state())


# ---------- Auth Helpers ----------
def _require_worker_auth(x_worker_token: str | None) -> None:
    if not x_worker_token or x_worker_token != WORKER_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid X-Worker-Token")


def _is_localhost(request: Request) -> bool:
    host = (request.client.host if request.client else "") or ""
    forwarded = request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for")
    return host in ("127.0.0.1", "::1", "localhost") and not forwarded


def _is_admin_authorized(request: Request, x_admin_pin: str | None) -> bool:
    return _is_localhost(request) or (
        x_admin_pin is not None and x_admin_pin.strip().upper() == ADMIN_PIN
    )


def _require_admin_auth(request: Request, x_admin_pin: str | None) -> None:
    if not _is_admin_authorized(request, x_admin_pin):
        raise HTTPException(status_code=401, detail="需要有效的 6 位开发者 PIN 码才能执行此运维操作")


DEFAULT_PERMISSIONS: dict[str, Any] = {
    "allowed_tasks": ["t2i", "i2i", "t2v", "i2v", "chat"],
    "allowed_models": [],
    "allowed_gpus": [],
    "allow_auto_boot": True,
    "allow_compute_tab": True,
    "allow_delete_assets": True,
    "allow_download": True,
    "max_jobs": 0,
}


def _resolve_access_context(
    request: Request,
    x_access_token: str | None = None,
    x_admin_pin: str | None = None,
    access_query: str | None = None,
) -> dict[str, Any]:
    token = (x_access_token or access_query or "").strip()
    is_admin = _is_admin_authorized(request, x_admin_pin)
    require_link = bool(get_setting("require_access_link", False))

    if token:
        link = get_access_link_by_token(token)
        if not link:
            raise HTTPException(status_code=403, detail="ACCESS_LINK_INVALID: 该专属访问链接无效或已被删除。")
        if not link["is_active"]:
            raise HTTPException(status_code=403, detail="ACCESS_LINK_DISABLED: 该专属访问链接已被管理员停用。")
        if link.get("expires_at") and str(link["expires_at"]) < utc_now_iso():
            raise HTTPException(status_code=403, detail="ACCESS_LINK_EXPIRED: 该专属访问链接已过期，请联系管理员续期。")
        touch_access_link_usage(link["link_id"], increment_jobs=False)
        vis = [link["workspace_id"]]
        if link["history_mode"] == "include_legacy" and "default" not in vis:
            vis.append("default")
        return {
            "mode": "link",
            "is_admin": False,
            "workspace_id": link["workspace_id"],
            "visible_workspaces": vis,
            "history_mode": link["history_mode"],
            "permissions": link["permissions"],
            "link": link,
            "require_access_link": require_link,
        }

    if require_link and not is_admin:
        raise HTTPException(
            status_code=403,
            detail="ACCESS_LINK_REQUIRED: 当前工作站已开启邀请制访问，请通过管理员生成的专属链接进入。",
        )

    return {
        "mode": "admin" if is_admin else "default",
        "is_admin": is_admin,
        "workspace_id": "default",
        "visible_workspaces": ["default"],
        "history_mode": "default",
        "permissions": dict(DEFAULT_PERMISSIONS),
        "link": None,
        "require_access_link": require_link,
    }


def _worker_matches_gpu_allowlist(worker: dict[str, Any], allowed_gpus: list[str]) -> bool:
    if not allowed_gpus:
        return True
    hay = f"{worker.get('worker_id', '')} {worker.get('gpu_name', '')} {worker.get('gpu_class', '')}".upper()
    return any(g.upper() in hay for g in allowed_gpus)


def _filter_workers_for_ctx(workers: list[dict[str, Any]], ctx: dict[str, Any]) -> list[dict[str, Any]]:
    perms = ctx["permissions"]
    allowed_gpus = [str(g).upper() for g in (perms.get("allowed_gpus") or [])]
    allow_auto_boot = bool(perms.get("allow_auto_boot", True))
    out: list[dict[str, Any]] = []
    for w in workers:
        if not _worker_matches_gpu_allowlist(w, allowed_gpus):
            continue
        if w.get("provider") == "colab_auto" and not allow_auto_boot and w.get("status") == "standby":
            continue
        out.append(w)
    return out


def _filter_models_for_ctx(models: list[dict[str, Any]], ctx: dict[str, Any]) -> list[dict[str, Any]]:
    perms = ctx["permissions"]
    allowed_tasks = set(perms.get("allowed_tasks") or ["t2i", "i2i", "t2v", "i2v"])
    allowed_models = set(perms.get("allowed_models") or [])
    out: list[dict[str, Any]] = []
    for m in models:
        if allowed_models and m["id"] not in allowed_models:
            continue
        matched_tasks = [t for t in m["tasks"] if t in allowed_tasks]
        if not matched_tasks:
            continue
        out.append({**m, "tasks": matched_tasks})
    return out


def _access_profile_payload(ctx: dict[str, Any]) -> dict[str, Any]:
    lnk = ctx.get("link")
    perms = ctx["permissions"]
    max_jobs = int(perms.get("max_jobs") or 0)
    used = int(lnk["jobs_used"]) if lnk else 0
    return {
        "mode": ctx["mode"],
        "label": lnk["label"] if lnk else ("开发者默认空间" if ctx["is_admin"] else "公开工作站"),
        "workspace_id": ctx["workspace_id"],
        "history_mode": ctx["history_mode"],
        "permissions": perms,
        "jobs_used": used,
        "max_jobs": max_jobs,
        "jobs_remaining": max(0, max_jobs - used) if max_jobs > 0 else None,
        "expires_at": lnk.get("expires_at") if lnk else None,
        "require_access_link": ctx["require_access_link"],
    }


# ---------- Request Models ----------
class CreateJobRequest(BaseModel):
    task_type: str = Field(..., pattern="^(t2i|i2i|t2v|i2v|chat)$")
    model_id: str
    prompt: str = Field(..., min_length=1, max_length=12000)
    negative_prompt: str = ""
    target_worker_id: str | None = None
    input_asset_ids: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)
    allow_demo_fallback: bool = False


class WorkerRegisterRequest(BaseModel):
    worker_id: str
    name: str
    provider: str = "colab"
    gpu_name: str = "Unknown GPU"
    gpu_class: str = "unknown"
    vram_total_mb: int = 0
    vram_used_mb: int = 0
    ram_total_mb: int = 0
    drive_free_gb: float | None = None
    loaded_model_id: str | None = None
    loading_model_id: str | None = None
    installed_models: list[str] = Field(default_factory=list)
    supported_tasks: list[str] = Field(default_factory=lambda: ["t2i", "i2i", "t2v", "i2v", "chat"])
    status: str = "online"
    status_message: str = "就绪"
    current_job_id: str | None = None


class WorkerCommandCreateRequest(BaseModel):
    action: str = Field(..., pattern="^(boot_only|load_model|unload_model|download_model|refresh_inventory)$")
    model_id: str | None = None
    load_mode: str = "auto"


class WorkerCommandUpdateRequest(BaseModel):
    status: str = Field(..., pattern="^(running|completed|failed)$")
    progress: int = 0
    message: str = ""


class WorkerJobProgressRequest(BaseModel):
    status: str = Field(..., pattern="^(claimed|loading_model|running|uploading)$")
    progress: int = 0
    stage_text: str = ""


class WorkerJobFailRequest(BaseModel):
    error_message: str


class WorkerJobTextResultRequest(BaseModel):
    response_text: str
    thinking_text: str = ""
    tokens_generated: int = 0
    tokens_per_sec: float = 0.0
    precision_mode: str = ""
    gpu_name: str = ""


def _resolve_auto_llm_model(workers: list[dict[str, Any]], target_worker_id: str | None, allowed_models: list[str]) -> str:
    """Match the best uncensored LLM tier automatically based on the selected/online GPU's VRAM."""
    candidates = [w for w in workers if w["status"] not in ("offline", "error")]
    picked = None
    if target_worker_id:
        picked = next((w for w in candidates if w["worker_id"] == target_worker_id), None)
    if not picked:
        # Prefer already-online live GPU over standby cards
        picked = next((w for w in candidates if w["provider"] not in ("colab_auto", "modal")), None) or (
            candidates[0] if candidates else None
        )
    vram_gb = (int(picked.get("vram_total_mb") or 0) / 1024.0) if picked else 24.0
    preferred = "qwen3.8-27b-uncensored" if vram_gb >= 36.0 else "qwen3-8b-uncensored"
    if allowed_models and preferred not in allowed_models:
        for fallback in ("qwen3-8b-uncensored", "qwen3.8-27b-uncensored"):
            if fallback in allowed_models:
                return fallback
    return preferred


def _all_workers() -> list[dict[str, Any]]:
    real = list_workers()
    return get_virtual_modal_workers() + get_virtual_colab_auto_workers(real) + real


def _enriched_models_current(workers: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    ws = workers if workers is not None else _all_workers()
    online = [w for w in ws if w["status"] != "offline"]
    mstate = load_modal_state()
    cstate = load_colab_api_state()
    colab_ready = bool(load_oauth_creds() and cstate.get("auto_boot_enabled", True))
    return get_enriched_models(
        online_workers=online,
        modal_volume_models=mstate.get("volume_models"),
        modal_sizes_gb=mstate.get("volume_sizes_gb"),
        modal_deployed=bool(mstate.get("deployed")),
        colab_api_ready=colab_ready,
        colab_drive_models=cstate.get("drive_models"),
    )


class ModalConfigUpdateRequest(BaseModel):
    enabled_gpus: list[str]


class ModalDownloadRequest(BaseModel):
    model_id: str


class ColabApiConfigRequest(BaseModel):
    auto_boot_enabled: bool | None = None
    idle_shutdown_minutes: int | None = Field(default=None, ge=0, le=240)
    default_accelerator: str | None = None
    quantize_8bit: bool | None = None
    enabled_accelerators: list[str] | None = None


class ColabApiStartRequest(BaseModel):
    accelerator: str = "L4"
    preload_model: str | None = None


class ColabApiStopRequest(BaseModel):
    runtime_name: str


class ColabApiOAuthUploadRequest(BaseModel):
    client_id: str = Field(..., min_length=10)
    client_secret: str = Field(..., min_length=6)
    refresh_token: str = Field(..., min_length=10)
    account_email: str = ""
    scopes: list[str] = Field(default_factory=list)


class AccessLinkPermissions(BaseModel):
    allowed_tasks: list[str] = Field(default_factory=lambda: ["t2i", "i2i", "t2v", "i2v", "chat"])
    allowed_models: list[str] = Field(default_factory=list)
    allowed_gpus: list[str] = Field(default_factory=list)
    allow_auto_boot: bool = True
    allow_compute_tab: bool = True
    allow_delete_assets: bool = True
    allow_download: bool = True
    max_jobs: int = Field(default=0, ge=0, le=100000)


class CreateAccessLinkRequest(BaseModel):
    label: str = Field(..., min_length=1, max_length=80)
    history_mode: str = Field(default="isolated", pattern="^(isolated|include_legacy)$")
    workspace_id: str | None = None
    permissions: AccessLinkPermissions = Field(default_factory=AccessLinkPermissions)
    expires_in_hours: int | None = Field(default=None, ge=1, le=8760)


class UpdateAccessLinkRequest(BaseModel):
    label: str | None = None
    history_mode: str | None = Field(default=None, pattern="^(isolated|include_legacy)$")
    permissions: AccessLinkPermissions | None = None
    is_active: bool | None = None
    expires_in_hours: int | None = Field(default=None, ge=0, le=8760)


class AccessPolicyRequest(BaseModel):
    require_access_link: bool


async def _bg_start_colab_runtime(
    accelerator: str,
    preload_model: str | None = None,
    triggered_by: str = "client",
    cmd_id: str | None = None,
) -> None:
    try:
        res = await start_colab_runtime(accelerator, preload_model=preload_model, triggered_by=triggered_by)
        if cmd_id:
            update_command(cmd_id, "completed", 100, f"云端显卡 {accelerator} 已开机上线 ({res.get('worker_id') or '就绪'})")
    except Exception as exc:
        if cmd_id:
            update_command(cmd_id, "failed", 0, f"开机失败：{exc}")


# ---------- Client / Studio Endpoints ----------
@app.get("/api/health")
def health() -> dict[str, Any]:
    workers = _all_workers()
    online = [w for w in workers if w["status"] != "offline"]
    return {
        "ok": True,
        "service": "prism-studio-control-plane",
        "online_workers": len(online),
        "modal_deployed": bool(load_modal_state().get("deployed")),
        "timestamp": utc_now_iso(),
    }


@app.get("/api/bootstrap")
def bootstrap(
    request: Request,
    x_access_token: str | None = Header(default=None),
    x_admin_pin: str | None = Header(default=None),
    access: str | None = Query(default=None),
) -> dict[str, Any]:
    local_admin = _is_localhost(request)
    is_admin_req = _is_admin_authorized(request, x_admin_pin)
    # Admin route /admin loads bootstrap without a client token even when private mode is on
    referer = request.headers.get("referer") or ""
    if "/admin" in referer and not (x_access_token or access):
        ctx = {
            "mode": "admin" if is_admin_req else "default",
            "is_admin": is_admin_req,
            "workspace_id": "default",
            "visible_workspaces": ["default"],
            "history_mode": "default",
            "permissions": dict(DEFAULT_PERMISSIONS),
            "link": None,
            "require_access_link": bool(get_setting("require_access_link", False)),
        }
    else:
        ctx = _resolve_access_context(request, x_access_token, x_admin_pin, access)

    all_workers = _all_workers()
    workers = _filter_workers_for_ctx(all_workers, ctx)
    online_workers = [w for w in workers if w["status"] not in ("offline", "error")]
    models = _filter_models_for_ctx(_enriched_models_current(all_workers), ctx)

    return {
        "studio_name": "Prism Studio · 自媒体 AI 视觉工作站",
        "drive_account": DRIVE_ACCOUNT_EMAIL if local_admin else "云端存储空间",
        "storage": get_drive_storage_summary() if local_admin else {"mounted": False, "drive_root": "", "used_gb": None, "free_gb": None, "total_gb": None},
        "output_dir": str(STUDIO_OUTPUTS_DIR) if local_admin else "",
        "public_url": get_public_url(),
        "is_local_admin": local_admin,
        "access_profile": _access_profile_payload(ctx),
        "modal": get_modal_status_summary(),
        "colab_api": get_colab_api_summary(include_admin_details=local_admin),
        "workers": workers,
        "online_worker_count": len(online_workers),
        "models": models,
        "gpu_tiers": GPU_TIERS,
        "image_resolutions": IMAGE_RESOLUTIONS,
        "video_resolutions": VIDEO_RESOLUTIONS,
        "presets": MEDIA_PRESETS,
        "recent_jobs": list_jobs(limit=30, workspace_ids=ctx["visible_workspaces"]),
        "recent_commands": list_commands(limit=20) if (is_admin_req or "/admin" in referer) else [],
    }


@app.get("/api/workers")
def api_list_workers(
    request: Request,
    x_access_token: str | None = Header(default=None),
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    referer = request.headers.get("referer") or ""
    if "/admin" in referer and not x_access_token:
        all_workers = _all_workers()
        return {
            "workers": all_workers,
            "models": _enriched_models_current(all_workers),
            "modal": get_modal_status_summary(),
            "colab_api": get_colab_api_summary(include_admin_details=_is_admin_authorized(request, x_admin_pin)),
            "commands": list_commands(limit=20),
        }
    ctx = _resolve_access_context(request, x_access_token, x_admin_pin)
    all_workers = _all_workers()
    workers = _filter_workers_for_ctx(all_workers, ctx)
    return {
        "workers": workers,
        "models": _filter_models_for_ctx(_enriched_models_current(all_workers), ctx),
        "modal": get_modal_status_summary(),
        "colab_api": get_colab_api_summary(include_admin_details=False),
        "access_profile": _access_profile_payload(ctx),
        "commands": [],
    }


@app.delete("/api/workers/{worker_id}")
def api_delete_worker(
    worker_id: str,
    request: Request,
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_admin_auth(request, x_admin_pin)
    if is_modal_worker_id(worker_id) or is_colab_auto_worker_id(worker_id):
        raise HTTPException(status_code=400, detail="弹性显卡档位请在管理后台取消勾选启用")
    ok = remove_worker(worker_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Worker not found")
    return {"ok": True}


@app.post("/api/workers/{worker_id}/command")
async def api_send_worker_command(
    worker_id: str,
    req: WorkerCommandCreateRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    x_access_token: str | None = Header(default=None),
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    ctx = _resolve_access_context(request, x_access_token, x_admin_pin)
    perms = ctx["permissions"]
    if not perms.get("allow_compute_tab", True):
        raise HTTPException(status_code=403, detail="当前访问链接无权操作显卡与模型切换")
    allowed_gpus = perms.get("allowed_gpus") or []
    if allowed_gpus and not any(g.upper() in worker_id.upper() for g in allowed_gpus):
        target_w = next((w for w in _all_workers() if w["worker_id"] == worker_id), None)
        if not target_w or not _worker_matches_gpu_allowlist(target_w, allowed_gpus):
            raise HTTPException(status_code=403, detail="当前访问链接无权使用该显卡档位")

    if is_colab_auto_worker_id(worker_id):
        if not perms.get("allow_auto_boot", True):
            raise HTTPException(status_code=403, detail="当前访问链接未开放自动开机权限，请等待管理员手动开机")
        if req.action == "boot_only":
            acc = pick_best_colab_accelerator("", worker_id) or worker_id.replace("colab-auto-", "").upper() or "L4"
            cmd_id = f"cmd_{uuid.uuid4().hex[:10]}"
            cmd = create_command(
                cmd_id,
                worker_id,
                req.action,
                {"provider": "colab_auto", "accelerator": acc},
            )
            update_command(cmd_id, "running", 15, f"正在通过云端算力 API 启动 {acc} 显卡（纯空卡上线，不预加载模型）...")
            asyncio.create_task(_bg_start_colab_runtime(acc, preload_model=None, triggered_by="manual_boot", cmd_id=cmd_id))
            return {"command": cmd}
        if req.action == "load_model":
            if not req.model_id or req.model_id not in MODEL_MAP:
                raise HTTPException(status_code=400, detail="无效的模型 ID")
            acc = pick_best_colab_accelerator(req.model_id, worker_id) or "L4"
            cmd_id = f"cmd_{uuid.uuid4().hex[:10]}"
            cmd = create_command(
                cmd_id,
                worker_id,
                req.action,
                {"model_id": req.model_id, "provider": "colab_auto", "accelerator": acc},
            )
            update_command(cmd_id, "running", 15, f"正在通过云端算力 API 启动 {acc} 显卡并预加载 {req.model_id}...")
            asyncio.create_task(_bg_start_colab_runtime(acc, preload_model=req.model_id, triggered_by="warmup", cmd_id=cmd_id))
            return {"command": cmd}
        raise HTTPException(status_code=400, detail="该显卡尚未开机，点击「立即开机」或提交任务将自动唤醒")

    if is_modal_worker_id(worker_id):
        if req.action in ("load_model", "download_model") and (not req.model_id or req.model_id not in MODEL_MAP):
            raise HTTPException(status_code=400, detail="无效的模型 ID")
        cmd_id = f"cmd_{uuid.uuid4().hex[:10]}"
        cmd = create_command(cmd_id, worker_id, req.action, {"model_id": req.model_id, "provider": "modal"})
        background_tasks.add_task(run_modal_command_async, cmd_id, worker_id, req.action, req.model_id)
        return {"command": cmd}

    worker = get_worker(worker_id)
    if not worker:
        raise HTTPException(status_code=404, detail="找不到该算力节点")
    if worker["status"] == "offline":
        raise HTTPException(status_code=409, detail="该算力节点当前离线")
    if worker["status"] in ("busy", "loading") and worker.get("current_job_id"):
        cur_job = get_job(worker["current_job_id"])
        if cur_job and cur_job.get("status") not in ("completed", "failed", "cancelled"):
            raise HTTPException(
                status_code=409,
                detail="当前显卡正在下载模型或执行创作任务，请先在创作台点击「取消任务」或等当前任务完成后，再切换模型或释放显存。",
            )

    payload: dict[str, Any] = {"load_mode": req.load_mode}
    if req.action in ("load_model", "download_model"):
        if not req.model_id or req.model_id not in MODEL_MAP:
            raise HTTPException(status_code=400, detail="无效的模型 ID")
        model = MODEL_MAP[req.model_id]
        payload.update(
            {
                "model_id": model["id"],
                "repo_id": model["repo_id"],
                "extra_repo_id": model.get("extra_repo_id"),
                "local_dir_name": model["local_dir_name"],
                "extra_dir_name": model.get("extra_dir_name"),
                "pipeline_kind": model["pipeline_kind"],
                "est_disk_gb": model["est_disk_gb"],
            }
        )

    # Deduplicate identical pending commands & supersede stale pending load/unload commands when user overrides
    for existing_cmd in list_commands(limit=15):
        if existing_cmd.get("worker_id") != worker_id or existing_cmd.get("status") != "pending":
            continue
        if (
            existing_cmd.get("action") == req.action
            and (existing_cmd.get("payload") or {}).get("model_id") == payload.get("model_id")
        ):
            return {"command": existing_cmd}
        if req.action in ("unload_model", "load_model") and existing_cmd.get("action") in ("unload_model", "load_model"):
            update_command(existing_cmd["command_id"], "failed", 0, "已被新的模型切换/中止指令替代")

    cmd_id = f"cmd_{uuid.uuid4().hex[:10]}"
    cmd = create_command(cmd_id, worker_id, req.action, payload)
    return {"command": cmd}


@app.get("/api/admin/modal/status")
def api_admin_modal_status() -> dict[str, Any]:
    return {"modal": get_modal_status_summary()}


@app.post("/api/admin/modal/probe")
async def api_admin_modal_probe() -> dict[str, Any]:
    await asyncio.to_thread(probe_modal_deployment_sync)
    return {"modal": get_modal_status_summary()}


@app.post("/api/admin/modal/config")
def api_admin_modal_config(req: ModalConfigUpdateRequest) -> dict[str, Any]:
    valid = [wid for wid in req.enabled_gpus if wid in MODAL_GPU_CATALOG]
    save_modal_state({"enabled_gpus": valid})
    return {"modal": get_modal_status_summary()}


@app.post("/api/admin/modal/download")
def api_admin_modal_download(req: ModalDownloadRequest, background_tasks: BackgroundTasks) -> dict[str, Any]:
    if req.model_id not in MODEL_MAP:
        raise HTTPException(status_code=400, detail="未知模型 ID")
    cmd_id = f"cmd_{uuid.uuid4().hex[:10]}"
    cmd = create_command(cmd_id, "modal-cpu", "download_model", {"model_id": req.model_id, "provider": "modal"})
    background_tasks.add_task(run_modal_command_async, cmd_id, "modal-cpu", "download_model", req.model_id)
    return {"command": cmd}


@app.post("/api/assets/upload")
async def api_upload_asset(
    request: Request,
    file: UploadFile = File(...),
    x_access_token: str | None = Header(default=None),
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    ctx = _resolve_access_context(request, x_access_token, x_admin_pin)
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="上传文件为空")
    if len(content) > 30 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="参考图单张不能超过 30 MB")
    asset = save_uploaded_reference(
        file.filename or "ref.png",
        content,
        file.content_type,
        workspace_id=ctx["workspace_id"],
    )
    return {"asset": asset}


@app.post("/api/jobs")
async def api_create_job(
    req: CreateJobRequest,
    background_tasks: BackgroundTasks,
    request: Request,
    x_access_token: str | None = Header(default=None),
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    ctx = _resolve_access_context(request, x_access_token, x_admin_pin)
    perms = ctx["permissions"]
    lnk = ctx.get("link")

    if req.task_type not in (perms.get("allowed_tasks") or ["t2i", "i2i", "t2v", "i2v", "chat"]):
        raise HTTPException(status_code=403, detail=f"当前访问链接未开放 {req.task_type.upper()} 模式")
    allowed_models = perms.get("allowed_models") or []
    workers = _filter_workers_for_ctx(_all_workers(), ctx)

    effective_model_id = req.model_id
    if req.task_type == "chat" and effective_model_id == "auto":
        effective_model_id = _resolve_auto_llm_model(workers, req.target_worker_id, allowed_models)

    if allowed_models and effective_model_id not in allowed_models:
        raise HTTPException(status_code=403, detail="当前访问链接未开放该模型权限")
    max_jobs = int(perms.get("max_jobs") or 0)
    if lnk and max_jobs > 0 and int(lnk["jobs_used"]) >= max_jobs:
        raise HTTPException(status_code=403, detail=f"当前专属链接生成次数已达上限（{max_jobs} 次），请联系管理员扩容")

    if effective_model_id not in MODEL_MAP:
        raise HTTPException(status_code=400, detail=f"未知模型：{effective_model_id}")
    model = MODEL_MAP[effective_model_id]
    if req.task_type not in model["tasks"]:
        raise HTTPException(
            status_code=400,
            detail=f"模型 {model['name']} 不支持 {req.task_type} 模式",
        )
    if req.task_type in ("i2i", "i2v") and not req.input_asset_ids:
        raise HTTPException(status_code=400, detail="图生图 / 图生视频模式必须先上传或选择至少 1 张参考图")
    # Ensure referenced input assets belong to caller's allowed workspaces
    for aid in req.input_asset_ids:
        ref_a = get_asset(aid)
        if not ref_a or ref_a.get("workspace_id", "default") not in ctx["visible_workspaces"]:
            raise HTTPException(status_code=403, detail="无权引用不属于当前空间的参考图")

    online_workers = [w for w in workers if w["status"] != "offline"]
    allow_auto_boot = bool(perms.get("allow_auto_boot", True))
    allowed_gpus = [str(g).upper() for g in (perms.get("allowed_gpus") or [])]

    chosen_modal_wid: str | None = None
    chosen_colab_acc: str | None = None
    resolved_target_worker_id: str | None = req.target_worker_id or None
    if req.target_worker_id:
        chosen = next((w for w in online_workers if w["worker_id"] == req.target_worker_id), None)
        # Auto-handover: if client selected colab-auto-A100 before boot and a real A100 is now online, route to the real A100!
        if not chosen and is_colab_auto_worker_id(req.target_worker_id):
            wanted_acc = req.target_worker_id.removeprefix("colab-auto-").upper()
            chosen = next(
                (
                    w
                    for w in online_workers
                    if w["provider"] not in ("modal", "colab_auto")
                    and w["status"] != "error"
                    and wanted_acc in (w.get("gpu_name") or "").upper()
                ),
                None,
            )
            if chosen:
                resolved_target_worker_id = chosen["worker_id"]
        if not chosen and not req.allow_demo_fallback:
            raise HTTPException(status_code=409, detail="你指定的显卡节点当前离线或不在本链接允许范围内，请重新选择")
        if chosen and chosen["provider"] == "modal":
            chosen_modal_wid = chosen["worker_id"]
        elif chosen and chosen["provider"] == "colab_auto":
            if not allow_auto_boot:
                raise HTTPException(status_code=403, detail="当前访问链接未开放自动开机权限，请等待管理员开启显卡")
            chosen_colab_acc = pick_best_colab_accelerator(effective_model_id, chosen["worker_id"])
    else:
        # Prefer already-running live GPU workers; else wake Colab API GPU; else route to Modal Serverless
        live_gpu = [w for w in online_workers if w["provider"] not in ("modal", "colab_auto") and w["status"] != "error"]
        if not live_gpu:
            if allow_auto_boot:
                cand_acc = pick_best_colab_accelerator(effective_model_id, None)
                if cand_acc and (not allowed_gpus or cand_acc in allowed_gpus):
                    chosen_colab_acc = cand_acc
                elif allowed_gpus:
                    for ag in allowed_gpus:
                        if any(w["worker_id"] == f"colab-auto-{ag}" for w in online_workers):
                            chosen_colab_acc = ag
                            break
            if not chosen_colab_acc and req.task_type != "chat":
                chosen_modal_wid = pick_best_modal_worker(effective_model_id, req.params or {})

    if chosen_modal_wid:
        mstate = load_modal_state()
        if effective_model_id not in (mstate.get("volume_models") or []):
            raise HTTPException(
                status_code=409,
                detail=f"Modal 云盘尚未拉取模型 {model['short_name']}，请先在管理后台 /admin 点击「拉取至 Modal 云盘」。",
            )

    is_demo = False
    if not online_workers and not chosen_colab_acc:
        if req.allow_demo_fallback:
            is_demo = True
        else:
            raise HTTPException(
                status_code=503,
                detail="当前暂无在线云端 GPU 算力节点。",
            )

    job_id = f"job_{uuid.uuid4().hex[:10]}"
    params = dict(req.params or {})
    if "seed" not in params or params["seed"] in (None, "", -1):
        params["seed"] = int.from_bytes(os.urandom(3), "big") % 2_147_483_647

    effective_target = (
        chosen_modal_wid
        if chosen_modal_wid
        else (None if chosen_colab_acc else resolved_target_worker_id)
    )

    job = create_job(
        {
            "job_id": job_id,
            "workspace_id": ctx["workspace_id"],
            "task_type": req.task_type,
            "model_id": effective_model_id,
            "target_worker_id": effective_target,
            "prompt": req.prompt.strip(),
            "negative_prompt": req.negative_prompt.strip(),
            "params": params,
            "input_asset_ids": req.input_asset_ids,
            "status": "queued",
            "progress": 5 if chosen_colab_acc else 0,
            "stage_text": (
                "[DEMO 演示模式] 准备生成占位样张"
                if is_demo
                else f"步骤 1/4 · 正在自动唤醒云端显卡 ({chosen_colab_acc}) 并部署推理环境..."
                if chosen_colab_acc
                else f"正在唤醒云端弹性显卡 ({MODAL_GPU_CATALOG[chosen_modal_wid]['gpu_name']})"
                if chosen_modal_wid
                else "已入队，等待在线 GPU 节点认领"
            ),
            "is_demo": is_demo,
        }
    )
    if lnk:
        touch_access_link_usage(lnk["link_id"], increment_jobs=True)

    touch_colab_activity(None)
    if is_demo:
        background_tasks.add_task(run_demo_job, job)
    elif chosen_colab_acc:
        asyncio.create_task(_bg_start_colab_runtime(chosen_colab_acc, preload_model=None, triggered_by="client_job"))
    elif chosen_modal_wid:
        background_tasks.add_task(run_modal_job_async, job, chosen_modal_wid)

    return {"job": job}


@app.get("/api/jobs")
def api_list_jobs(
    request: Request,
    limit: int = Query(default=40, ge=1, le=200),
    x_access_token: str | None = Header(default=None),
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    referer = request.headers.get("referer") or ""
    if "/admin" in referer and not x_access_token:
        return {"jobs": list_jobs(limit=limit, workspace_ids=["default"])}
    ctx = _resolve_access_context(request, x_access_token, x_admin_pin)
    return {"jobs": list_jobs(limit=limit, workspace_ids=ctx["visible_workspaces"])}


@app.get("/api/jobs/{job_id}")
def api_get_job(
    job_id: str,
    request: Request,
    x_access_token: str | None = Header(default=None),
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    ctx = _resolve_access_context(request, x_access_token, x_admin_pin)
    job = get_job(job_id)
    if not job or job.get("workspace_id", "default") not in ctx["visible_workspaces"]:
        raise HTTPException(status_code=404, detail="Job not found")
    return {"job": job}


@app.post("/api/jobs/{job_id}/cancel")
def api_cancel_job(
    job_id: str,
    request: Request,
    x_access_token: str | None = Header(default=None),
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    ctx = _resolve_access_context(request, x_access_token, x_admin_pin)
    job = get_job(job_id)
    if not job or job.get("workspace_id", "default") not in ctx["visible_workspaces"]:
        raise HTTPException(status_code=404, detail="Job not found")
    if job["status"] in ("completed", "failed", "cancelled"):
        return {"job": job}
    updated = update_job(
        job_id,
        status="cancelled",
        stage_text="已由用户取消",
        finished_at=utc_now_iso(),
    )
    return {"job": updated}


@app.get("/api/gallery")
def api_gallery(
    request: Request,
    media_type: str = "all",
    task_type: str = "all",
    source: str = "all",
    favorite_only: bool = False,
    q: str = "",
    x_access_token: str | None = Header(default=None),
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    referer = request.headers.get("referer") or ""
    if "/admin" in referer and not x_access_token:
        vis = ["default"]
    else:
        ctx = _resolve_access_context(request, x_access_token, x_admin_pin)
        vis = ctx["visible_workspaces"]
    items = list_assets(
        media_type=media_type,
        task_type=task_type,
        source=source,
        favorite_only=favorite_only,
        query=q.strip() or None,
        workspace_ids=vis,
    )
    return {"items": items, "storage": get_drive_storage_summary()}


@app.post("/api/gallery/rescan")
def api_gallery_rescan(
    request: Request,
    x_access_token: str | None = Header(default=None),
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    _resolve_access_context(request, x_access_token, x_admin_pin)
    res = scan_drive_gallery()
    return {"ok": True, **res}


@app.post("/api/gallery/{asset_id}/favorite")
def api_toggle_favorite(
    asset_id: str,
    request: Request,
    x_access_token: str | None = Header(default=None),
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    ctx = _resolve_access_context(request, x_access_token, x_admin_pin)
    existing = get_asset(asset_id)
    if not existing or existing.get("workspace_id", "default") not in ctx["visible_workspaces"]:
        raise HTTPException(status_code=404, detail="Asset not found")
    asset = toggle_asset_favorite(asset_id)
    return {"asset": asset}


@app.delete("/api/gallery/{asset_id}")
def api_delete_asset(
    asset_id: str,
    request: Request,
    x_access_token: str | None = Header(default=None),
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    ctx = _resolve_access_context(request, x_access_token, x_admin_pin)
    if not ctx["permissions"].get("allow_delete_assets", True):
        raise HTTPException(status_code=403, detail="当前访问链接未开放删除作品权限")
    asset = get_asset(asset_id)
    if not asset or asset.get("workspace_id", "default") != ctx["workspace_id"]:
        raise HTTPException(status_code=403, detail="只能删除当前专属空间内自己生成的作品")
    if asset["source"] == "legacy_drive":
        raise HTTPException(status_code=403, detail="历史云盘原目录作品为只读保护，不允许在工作站内删除")
    fp = Path(asset["local_path"])
    if fp.exists():
        try:
            fp.unlink()
        except OSError:
            pass
    sidecar = fp.with_suffix(fp.suffix + ".meta.json")
    if sidecar.exists():
        try:
            sidecar.unlink()
        except OSError:
            pass
    delete_asset_record(asset_id)
    return {"ok": True}


@app.get("/api/media/{asset_id}")
def api_serve_media(
    asset_id: str,
    request: Request,
    access: str | None = Query(default=None),
    x_access_token: str | None = Header(default=None),
    x_admin_pin: str | None = Header(default=None),
):
    asset = get_asset(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    if not _is_admin_authorized(request, x_admin_pin):
        ctx = _resolve_access_context(request, x_access_token, x_admin_pin, access)
        if asset.get("workspace_id", "default") not in ctx["visible_workspaces"]:
            raise HTTPException(status_code=403, detail="无权访问该隔离空间的媒体文件")
    fp = Path(asset["local_path"])
    if not fp.exists():
        raise HTTPException(status_code=404, detail="云盘文件尚未同步到本机或已被移动")

    file_size = fp.stat().st_size
    range_header = request.headers.get("range")
    if range_header and asset["media_type"] == "video":
        # Byte-range streaming for smooth HTML5 video playback/seeking
        range_val = range_header.strip().replace("bytes=", "")
        parts = range_val.split("-")
        start = int(parts[0]) if parts[0] else 0
        end = int(parts[1]) if len(parts) > 1 and parts[1] else file_size - 1
        end = min(end, file_size - 1)
        length = end - start + 1

        def _iter_file():
            with fp.open("rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(65536, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        return StreamingResponse(
            _iter_file(),
            status_code=206,
            media_type=asset["mime_type"],
            headers={
                "Content-Range": f"bytes {start}-{end}/{file_size}",
                "Accept-Ranges": "bytes",
                "Content-Length": str(length),
            },
        )

    return FileResponse(str(fp), media_type=asset["mime_type"], filename=asset["filename"])


@app.get("/api/admin/colab-api/status")
def api_admin_colab_api_status(
    request: Request,
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    authorized = _is_admin_authorized(request, x_admin_pin)
    return {
        "authorized": authorized,
        "colab_api": get_colab_api_summary(include_admin_details=authorized),
    }


@app.post("/api/admin/colab-api/sync")
async def api_admin_colab_api_sync(
    request: Request,
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_admin_auth(request, x_admin_pin)
    await sync_colab_api_state()
    return {"authorized": True, "colab_api": get_colab_api_summary(include_admin_details=True)}


@app.post("/api/admin/colab-api/config")
def api_admin_colab_api_config(
    req: ColabApiConfigRequest,
    request: Request,
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_admin_auth(request, x_admin_pin)
    patch: dict[str, Any] = {}
    if req.auto_boot_enabled is not None:
        patch["auto_boot_enabled"] = req.auto_boot_enabled
    if req.idle_shutdown_minutes is not None:
        patch["idle_shutdown_minutes"] = req.idle_shutdown_minutes
    if req.default_accelerator is not None:
        patch["default_accelerator"] = req.default_accelerator.upper()
    if req.quantize_8bit is not None:
        patch["quantize_8bit"] = req.quantize_8bit
    if req.enabled_accelerators is not None:
        patch["enabled_accelerators"] = [a.upper() for a in req.enabled_accelerators]
    save_colab_api_state(patch)
    return {"authorized": True, "colab_api": get_colab_api_summary(include_admin_details=True)}


@app.post("/api/admin/colab-api/start")
async def api_admin_colab_api_start(
    req: ColabApiStartRequest,
    request: Request,
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_admin_auth(request, x_admin_pin)
    if not load_oauth_creds():
        raise HTTPException(status_code=400, detail="尚未完成 Google Colab API 授权，请先运行本机一键授权脚本。")
    acc = req.accelerator.upper()
    asyncio.create_task(_bg_start_colab_runtime(acc, preload_model=req.preload_model, triggered_by="admin"))
    await asyncio.sleep(0.15)
    return {"ok": True, "accelerator": acc, "colab_api": get_colab_api_summary(include_admin_details=True)}


@app.post("/api/admin/colab-api/stop")
async def api_admin_colab_api_stop(
    req: ColabApiStopRequest,
    request: Request,
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_admin_auth(request, x_admin_pin)
    res = await stop_colab_runtime(req.runtime_name)
    return {**res, "colab_api": get_colab_api_summary(include_admin_details=True)}


@app.get("/api/admin/colab-api/log")
async def api_admin_colab_api_log(
    runtime_name: str,
    request: Request,
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_admin_auth(request, x_admin_pin)
    log_text = await fetch_runtime_boot_log(runtime_name)
    return {"ok": True, "runtime_name": runtime_name, "log": log_text}


@app.post("/api/admin/colab-api/oauth")
async def api_admin_colab_api_oauth(
    req: ColabApiOAuthUploadRequest,
    request: Request,
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_admin_auth(request, x_admin_pin)
    save_oauth_creds(req.model_dump())
    await sync_colab_api_state()
    return {"ok": True, "colab_api": get_colab_api_summary(include_admin_details=True)}


# ---------- Developer Multi-Tenant Access Links & Isolation Endpoints ----------
def _share_base_url(request: Request) -> str:
    return (get_public_url() or str(request.base_url)).rstrip("/")


@app.get("/api/admin/access-links")
def api_admin_list_access_links(
    request: Request,
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_admin_auth(request, x_admin_pin)
    base = _share_base_url(request)
    links = list_access_links()
    for lnk in links:
        lnk["share_url"] = f"{base}/?access={lnk['token']}"
    return {
        "ok": True,
        "require_access_link": bool(get_setting("require_access_link", False)),
        "base_url": base,
        "links": links,
    }


@app.post("/api/admin/access-policy")
def api_admin_update_access_policy(
    req: AccessPolicyRequest,
    request: Request,
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_admin_auth(request, x_admin_pin)
    set_setting("require_access_link", bool(req.require_access_link))
    return {"ok": True, "require_access_link": bool(req.require_access_link)}


@app.post("/api/admin/access-links")
def api_admin_create_access_link(
    req: CreateAccessLinkRequest,
    request: Request,
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_admin_auth(request, x_admin_pin)
    link_id = f"lnk_{uuid.uuid4().hex[:10]}"
    token = f"prism_{secrets.token_urlsafe(18)}"
    ws_id = (req.workspace_id or "").strip() or f"ws_{uuid.uuid4().hex[:10]}"
    expires_at = None
    if req.expires_in_hours:
        expires_at = (
            dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=int(req.expires_in_hours))
        ).isoformat(timespec="seconds")
    link = create_access_link(
        {
            "link_id": link_id,
            "token": token,
            "label": req.label.strip(),
            "workspace_id": ws_id,
            "history_mode": req.history_mode,
            "permissions": req.permissions.model_dump(),
            "expires_at": expires_at,
        }
    )
    base = _share_base_url(request)
    link["share_url"] = f"{base}/?access={link['token']}"
    link["asset_count"] = 0
    link["job_count"] = 0
    return {"ok": True, "link": link}


@app.patch("/api/admin/access-links/{link_id}")
def api_admin_update_access_link(
    link_id: str,
    req: UpdateAccessLinkRequest,
    request: Request,
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_admin_auth(request, x_admin_pin)
    existing = get_access_link_by_id(link_id)
    if not existing:
        raise HTTPException(status_code=404, detail="找不到该专属链接")
    fields: dict[str, Any] = {}
    if req.label is not None:
        fields["label"] = req.label.strip()
    if req.history_mode is not None:
        fields["history_mode"] = req.history_mode
    if req.permissions is not None:
        fields["permissions"] = req.permissions.model_dump()
    if req.is_active is not None:
        fields["is_active"] = req.is_active
    if req.expires_in_hours is not None:
        fields["expires_at"] = (
            None
            if req.expires_in_hours == 0
            else (
                dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=int(req.expires_in_hours))
            ).isoformat(timespec="seconds")
        )
    updated = update_access_link(link_id, **fields)
    base = _share_base_url(request)
    if updated:
        updated["share_url"] = f"{base}/?access={updated['token']}"
    return {"ok": True, "link": updated}


@app.post("/api/admin/access-links/{link_id}/purge")
def api_admin_purge_link_workspace(
    link_id: str,
    request: Request,
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_admin_auth(request, x_admin_pin)
    lnk = get_access_link_by_id(link_id)
    if not lnk:
        raise HTTPException(status_code=404, detail="找不到该专属链接")
    if lnk["workspace_id"] == "default":
        raise HTTPException(status_code=400, detail="不允许从子链接直接清空默认主空间")
    paths = purge_workspace_records(lnk["workspace_id"])
    for p_str in paths:
        fp = Path(p_str)
        if fp.exists():
            try:
                fp.unlink()
            except OSError:
                pass
        sc = fp.with_suffix(fp.suffix + ".meta.json")
        if sc.exists():
            try:
                sc.unlink()
            except OSError:
                pass
    return {"ok": True, "deleted_files": len(paths)}


@app.delete("/api/admin/access-links/{link_id}")
def api_admin_delete_access_link(
    link_id: str,
    request: Request,
    purge_data: bool = Query(default=False),
    x_admin_pin: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_admin_auth(request, x_admin_pin)
    lnk = get_access_link_by_id(link_id)
    if not lnk:
        raise HTTPException(status_code=404, detail="找不到该专属链接")
    if purge_data and lnk["workspace_id"] != "default":
        paths = purge_workspace_records(lnk["workspace_id"])
        for p_str in paths:
            fp = Path(p_str)
            if fp.exists():
                try:
                    fp.unlink()
                except OSError:
                    pass
    delete_access_link(link_id)
    return {"ok": True}


@app.get("/api/admin/colab-connect")
def api_colab_connect_info(request: Request, x_admin_pin: str | None = Header(default=None)) -> dict[str, Any]:
    """Expose Colab connection config only to localhost developer or with valid admin PIN."""
    authorized = _is_localhost(request) or (x_admin_pin is not None and x_admin_pin.strip().upper() == ADMIN_PIN)
    public_url = get_public_url() or str(request.base_url).rstrip("/")
    if not authorized:
        return {
            "authorized": False,
            "control_plane_url": public_url,
            "worker_token": None,
            "notebook_drive_path": "/content/drive/MyDrive/Colab Notebooks/PrismStudio_Colab_Worker.ipynb",
            "hint": "公网访问时需输入本机启动终端打印的开发者 PIN 码才能查看 Worker 接入密钥（本机 localhost 打开则免密可见）。",
        }
    return {
        "authorized": True,
        "control_plane_url": public_url,
        "worker_token": WORKER_TOKEN,
        "notebook_drive_path": "/content/drive/MyDrive/Colab Notebooks/PrismStudio_Colab_Worker.ipynb",
        "snippet": (
            f'CONTROL_PLANE_URL = "{public_url}"\n'
            f'WORKER_TOKEN = "{WORKER_TOKEN}"\n'
            'WORKER_NAME = "Colab-A100-主节点"\n'
        ),
    }


def _should_abort_loading(req: WorkerRegisterRequest) -> bool:
    """Return True if a worker doing a standalone model preload/warmup should abort immediately."""
    if req.status != "loading" or req.current_job_id:
        return False
    for cmd in list_commands(limit=15):
        if cmd.get("worker_id") != req.worker_id or cmd.get("status") != "pending":
            continue
        act = cmd.get("action")
        if act == "unload_model":
            return True
        if act == "load_model":
            want_mid = (cmd.get("payload") or {}).get("model_id")
            if not req.loading_model_id or (want_mid and want_mid != req.loading_model_id):
                return True
    if req.loading_model_id:
        for job in list_jobs(limit=15):
            if job.get("status") != "queued":
                continue
            target_wid = job.get("target_worker_id")
            if target_wid and target_wid != req.worker_id:
                continue
            if job.get("model_id") and job.get("model_id") != req.loading_model_id:
                return True
    return False


# ---------- Worker Protocol Endpoints (Called Outbound by Colab / Modal / RunPod) ----------
@app.post("/api/worker/register")
def worker_register(
    req: WorkerRegisterRequest,
    x_worker_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_worker_auth(x_worker_token)
    worker = upsert_worker(req.model_dump(exclude={"loading_model_id"}))
    touch_colab_activity(req.worker_id, req.name)
    cancel_current = False
    if req.current_job_id:
        cur_job = get_job(req.current_job_id)
        if cur_job and cur_job.get("status") == "cancelled":
            cancel_current = True
    abort_loading = _should_abort_loading(req)
    return {
        "ok": True,
        "worker": worker,
        "cancel_current_job": cancel_current,
        "abort_loading": abort_loading,
    }


@app.post("/api/worker/heartbeat")
def worker_heartbeat(
    req: WorkerRegisterRequest,
    x_worker_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_worker_auth(x_worker_token)
    worker = upsert_worker(req.model_dump(exclude={"loading_model_id"}))

    cancel_current = False
    if req.current_job_id:
        cur_job = get_job(req.current_job_id)
        if cur_job and cur_job.get("status") == "cancelled":
            cancel_current = True
    abort_loading = _should_abort_loading(req)

    if req.status in ("busy", "loading") or req.current_job_id:
        touch_colab_activity(req.worker_id, req.name)

    next_command = None
    next_job = None
    if req.status == "online" and not req.current_job_id:
        next_command = claim_next_command_for_worker(req.worker_id)
        if not next_command:
            next_job = claim_next_job_for_worker(req.worker_id, req.supported_tasks)
            if next_job:
                touch_colab_activity(req.worker_id, req.name)
                # Attach input asset metadata so Colab can load from Drive or fetch via HTTP
                resolved_inputs = []
                for aid in next_job.get("input_asset_ids") or []:
                    a = get_asset(aid)
                    if a:
                        resolved_inputs.append(
                            {
                                "asset_id": a["asset_id"],
                                "filename": a["filename"],
                                "drive_path": a.get("drive_path"),
                                "download_url": f"/api/worker/assets/{a['asset_id']}",
                            }
                        )
                next_job["input_assets"] = resolved_inputs
                next_job["model_spec"] = MODEL_MAP.get(next_job["model_id"])

    return {
        "ok": True,
        "worker": worker,
        "command": next_command,
        "job": next_job,
        "cancel_current_job": cancel_current,
        "abort_loading": abort_loading,
    }


@app.post("/api/worker/commands/{command_id}/update")
def worker_command_update(
    command_id: str,
    req: WorkerCommandUpdateRequest,
    x_worker_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_worker_auth(x_worker_token)
    cmd = update_command(command_id, req.status, req.progress, req.message)
    if not cmd:
        raise HTTPException(status_code=404, detail="Command not found")
    touch_colab_activity(cmd.get("worker_id"))
    return {"ok": True, "command": cmd}


@app.post("/api/worker/jobs/{job_id}/progress")
def worker_job_progress(
    job_id: str,
    req: WorkerJobProgressRequest,
    x_worker_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_worker_auth(x_worker_token)
    existing = get_job(job_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Job not found")
    # Never resurrect a job the user already cancelled; tell worker to abort immediately!
    if existing.get("status") == "cancelled":
        return {"ok": True, "cancelled": True, "job": existing}
    job = update_job(job_id, status=req.status, progress=req.progress, stage_text=req.stage_text)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    touch_colab_activity(job.get("assigned_worker_id"))
    return {"ok": True, "cancelled": False, "job": job}


@app.post("/api/worker/jobs/{job_id}/artifact")
async def worker_job_artifact(
    job_id: str,
    file: UploadFile = File(...),
    media_type: str = Form("image"),
    drive_path: str = Form(""),
    width: int | None = Form(None),
    height: int | None = Form(None),
    duration_sec: float | None = Form(None),
    x_worker_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_worker_auth(x_worker_token)
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.get("status") == "cancelled":
        await file.read()
        return {"ok": True, "cancelled": True, "job": job, "asset": None}
    touch_colab_activity(job.get("assigned_worker_id"))
    content = await file.read()
    asset = save_studio_output(
        job=job,
        filename=file.filename or (f"{job_id}.mp4" if media_type == "video" else f"{job_id}.png"),
        content=content,
        media_type=media_type,
        drive_path_hint=drive_path or None,
        width=width,
        height=height,
        duration_sec=duration_sec,
        is_demo=False,
    )
    updated_job = update_job(
        job_id,
        status="completed",
        progress=100,
        stage_text="生成完成，已持久化至 Google 云盘",
        output_asset_id=asset["asset_id"],
        finished_at=utc_now_iso(),
    )
    return {"ok": True, "cancelled": False, "job": updated_job, "asset": asset}


@app.post("/api/worker/jobs/{job_id}/text-result")
def worker_job_text_result(
    job_id: str,
    req: WorkerJobTextResultRequest,
    x_worker_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_worker_auth(x_worker_token)
    job = get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    if job.get("status") == "cancelled":
        return {"ok": True, "cancelled": True, "job": job}
    touch_colab_activity(job.get("assigned_worker_id"))
    merged_params = dict(job.get("params") or {})
    merged_params["response_text"] = req.response_text
    if req.thinking_text:
        merged_params["thinking_text"] = req.thinking_text
    merged_params["tokens_generated"] = req.tokens_generated
    merged_params["tokens_per_sec"] = round(float(req.tokens_per_sec or 0.0), 1)
    if req.precision_mode:
        merged_params["precision_mode"] = req.precision_mode
    if req.gpu_name:
        merged_params["gpu_name"] = req.gpu_name

    # Persist updated params + mark completed
    from .db import get_conn
    with get_conn() as conn:
        conn.execute(
            "UPDATE jobs SET params_json = ? WHERE job_id = ?",
            (__import__("json").dumps(merged_params, ensure_ascii=False), job_id),
        )
    speed_note = f" · {req.tokens_per_sec:.1f} tok/s" if req.tokens_per_sec > 0 else ""
    updated_job = update_job(
        job_id,
        status="completed",
        progress=100,
        stage_text=f"回复生成完成（{req.tokens_generated} tokens{speed_note}）",
        finished_at=utc_now_iso(),
    )
    return {"ok": True, "cancelled": False, "job": updated_job}


@app.post("/api/worker/jobs/{job_id}/fail")
def worker_job_fail(
    job_id: str,
    req: WorkerJobFailRequest,
    x_worker_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_worker_auth(x_worker_token)
    existing = get_job(job_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Job not found")
    if existing.get("status") == "cancelled":
        return {"ok": True, "cancelled": True, "job": existing}
    job = update_job(
        job_id,
        status="failed",
        stage_text="执行失败",
        error_message=req.error_message,
        finished_at=utc_now_iso(),
    )
    return {"ok": True, "cancelled": False, "job": job}


@app.get("/api/worker/assets/{asset_id}")
def worker_download_asset(
    asset_id: str,
    x_worker_token: str | None = Header(default=None),
):
    _require_worker_auth(x_worker_token)
    asset = get_asset(asset_id)
    if not asset:
        raise HTTPException(status_code=404, detail="Asset not found")
    fp = Path(asset["local_path"])
    if not fp.exists():
        raise HTTPException(status_code=404, detail="Asset file missing")
    return FileResponse(str(fp), media_type=asset["mime_type"], filename=asset["filename"])


@app.get("/api/worker/colab-script")
def worker_download_colab_script(
    x_worker_token: str | None = Header(default=None),
):
    _require_worker_auth(x_worker_token)
    script_path = Path(__file__).resolve().parent.parent / "colab" / "colab_worker.py"
    if not script_path.exists():
        raise HTTPException(status_code=404, detail="colab_worker.py not found")
    return FileResponse(str(script_path), media_type="text/x-python", filename="colab_worker.py")


@app.get("/api/worker/drive-token")
async def worker_drive_token(
    x_worker_token: str | None = Header(default=None),
) -> dict[str, Any]:
    _require_worker_auth(x_worker_token)
    if not load_oauth_creds():
        raise HTTPException(status_code=404, detail="Colab OAuth not configured")
    tok = await get_fresh_access_token()
    return {"access_token": tok}


# ---------- Single-Origin SPA Static Hosting ----------
if FRONTEND_DIST_DIR.exists() and (FRONTEND_DIST_DIR / "assets").exists():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST_DIR / "assets")), name="assets")


@app.get("/{full_path:path}")
def serve_spa(full_path: str):
    if full_path.startswith("api/"):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    index_file = FRONTEND_DIST_DIR / "index.html"
    if index_file.exists():
        if full_path:
            try:
                dist_root = FRONTEND_DIST_DIR.resolve()
                candidate = (dist_root / full_path).resolve()
                if candidate.is_relative_to(dist_root) and candidate.is_file():
                    return FileResponse(str(candidate))
            except Exception:
                pass
        return FileResponse(str(index_file))
    return HTMLResponse(
        "<h2>Prism Studio 后端运行中</h2><p>前端尚未构建，请运行构建脚本后再刷新。</p>",
        status_code=200,
    )
