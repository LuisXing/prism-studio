from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import traceback
from pathlib import Path
from typing import Any

from .config import RUNTIME_DATA_DIR
from .db import get_asset, update_command, update_job, utc_now_iso
from .storage import save_studio_output

MODAL_APP_NAME = os.environ.get("PRISM_MODAL_APP_NAME", "prism-studio-gpu")
MODAL_STATE_PATH = RUNTIME_DATA_DIR / "modal_state.json"

MODAL_GPU_CATALOG: dict[str, dict[str, Any]] = {
    "modal-l4": {
        "worker_id": "modal-l4",
        "cls_name": "PrismGpuL4",
        "name": "弹性算力 · L4 性价比卡",
        "gpu_name": "NVIDIA L4 · 24GB",
        "gpu_class": "l4-24",
        "vram_total_mb": 24576,
        "ram_total_mb": 49152,
        "est_hr_usd": 0.80,
        "supported_tasks": ["t2i", "i2i", "t2v", "i2v"],
        "status_message": "按秒弹性就绪（闲置 0 费 · 自动伸缩）",
    },
    "modal-l40s": {
        "worker_id": "modal-l40s",
        "cls_name": "PrismGpuL40S",
        "name": "弹性算力 · L40S 极速旗舰",
        "gpu_name": "NVIDIA L40S · 48GB",
        "gpu_class": "l40s-48",
        "vram_total_mb": 49152,
        "ram_total_mb": 65536,
        "est_hr_usd": 1.95,
        "supported_tasks": ["t2i", "i2i", "t2v", "i2v"],
        "status_message": "按秒弹性就绪（48GB 整卡免 Offload · 极速）",
    },
    "modal-a100-40": {
        "worker_id": "modal-a100-40",
        "cls_name": "PrismGpuA100_40",
        "name": "弹性算力 · A100 40GB",
        "gpu_name": "NVIDIA A100 · 40GB",
        "gpu_class": "a100-40",
        "vram_total_mb": 40960,
        "ram_total_mb": 65536,
        "est_hr_usd": 2.10,
        "supported_tasks": ["t2i", "i2i", "t2v", "i2v"],
        "status_message": "按秒弹性就绪（高带宽 HBM2e）",
    },
    "modal-a100-80": {
        "worker_id": "modal-a100-80",
        "cls_name": "PrismGpuA100_80",
        "name": "弹性算力 · A100 80GB 旗舰",
        "gpu_name": "NVIDIA A100 · 80GB",
        "gpu_class": "a100-80",
        "vram_total_mb": 81920,
        "ram_total_mb": 81920,
        "est_hr_usd": 2.50,
        "supported_tasks": ["t2i", "i2i", "t2v", "i2v"],
        "status_message": "按秒弹性就绪（80GB 整卡无压力）",
    },
}

_STATE_LOCK = threading.RLock()


def _default_state() -> dict[str, Any]:
    return {
        "deployed": False,
        "enabled_gpus": ["modal-l4", "modal-l40s"],
        "volume_models": [],
        "volume_sizes_gb": {},
        "last_checked_at": None,
        "last_error": None,
    }


def load_modal_state() -> dict[str, Any]:
    with _STATE_LOCK:
        if MODAL_STATE_PATH.exists():
            try:
                data = json.loads(MODAL_STATE_PATH.read_text(encoding="utf-8"))
                merged = _default_state()
                merged.update(data)
                return merged
            except Exception:
                pass
        return _default_state()


def save_modal_state(patch: dict[str, Any]) -> dict[str, Any]:
    with _STATE_LOCK:
        state = load_modal_state()
        state.update(patch)
        MODAL_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        MODAL_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        return state


def is_modal_authenticated() -> bool:
    if os.environ.get("MODAL_TOKEN_ID") and os.environ.get("MODAL_TOKEN_SECRET"):
        return True
    toml_path = Path.home() / ".modal.toml"
    return toml_path.exists() and toml_path.stat().st_size > 20


def is_modal_worker_id(worker_id: str | None) -> bool:
    return bool(worker_id and worker_id in MODAL_GPU_CATALOG)


def get_modal_status_summary() -> dict[str, Any]:
    state = load_modal_state()
    return {
        "app_name": MODAL_APP_NAME,
        "authenticated": is_modal_authenticated(),
        "deployed": bool(state.get("deployed")),
        "enabled_gpus": list(state.get("enabled_gpus") or []),
        "available_gpus": list(MODAL_GPU_CATALOG.values()),
        "volume_models": list(state.get("volume_models") or []),
        "volume_sizes_gb": dict(state.get("volume_sizes_gb") or {}),
        "last_checked_at": state.get("last_checked_at"),
        "last_error": state.get("last_error"),
    }


def get_virtual_modal_workers() -> list[dict[str, Any]]:
    """Expose enabled Modal Serverless GPUs as online GPU nodes for the frontend."""
    if not is_modal_authenticated():
        return []
    state = load_modal_state()
    if not state.get("deployed"):
        return []

    installed = list(state.get("volume_models") or [])
    now = time.time()
    out: list[dict[str, Any]] = []
    for wid in state.get("enabled_gpus") or []:
        spec = MODAL_GPU_CATALOG.get(wid)
        if not spec:
            continue
        out.append(
            {
                "worker_id": spec["worker_id"],
                "name": spec["name"],
                "provider": "modal",
                "gpu_name": spec["gpu_name"],
                "gpu_class": spec["gpu_class"],
                "vram_total_mb": spec["vram_total_mb"],
                "vram_used_mb": 0,
                "ram_total_mb": spec["ram_total_mb"],
                "drive_free_gb": None,
                "loaded_model_id": None,
                "installed_models": installed,
                "supported_tasks": spec["supported_tasks"],
                "status": "online",
                "status_message": spec["status_message"],
                "current_job_id": None,
                "last_heartbeat": now,
                "seconds_since_heartbeat": 0,
                "created_at": state.get("last_checked_at") or utc_now_iso(),
            }
        )
    return out


def probe_modal_deployment_sync() -> dict[str, Any]:
    """Query Modal app `prism-studio-gpu` directly to confirm deployment and volume models."""
    if not is_modal_authenticated():
        return save_modal_state(
            {
                "deployed": False,
                "last_checked_at": utc_now_iso(),
                "last_error": "本机尚未登录 Modal（请先运行 modal setup 完成浏览器授权）",
            }
        )
    try:
        import modal

        fn = modal.Function.from_name(MODAL_APP_NAME, "list_volume_models")
        res = fn.remote()
        return save_modal_state(
            {
                "deployed": True,
                "volume_models": list(res.get("installed_models") or []),
                "volume_sizes_gb": dict(res.get("sizes_gb") or {}),
                "last_checked_at": utc_now_iso(),
                "last_error": None,
            }
        )
    except Exception as exc:
        return save_modal_state(
            {
                "deployed": False,
                "last_checked_at": utc_now_iso(),
                "last_error": f"{type(exc).__name__}: {exc}",
            }
        )


def pick_best_modal_worker(model_id: str, params: dict[str, Any]) -> str | None:
    """When client leaves GPU on 'auto', choose the most cost-effective enabled Modal GPU."""
    state = load_modal_state()
    if not (is_modal_authenticated() and state.get("deployed")):
        return None
    enabled = [w for w in (state.get("enabled_gpus") or []) if w in MODAL_GPU_CATALOG]
    if not enabled:
        return None

    width = int(params.get("width") or 1024)
    height = int(params.get("height") or 1024)
    need_high_vram = (model_id == "wan2.1-i2v-14b-480p") or (max(width, height) >= 2000)

    preferred_order = (
        ["modal-l40s", "modal-a100-40", "modal-a100-80", "modal-l4"]
        if need_high_vram
        else ["modal-l4", "modal-l40s", "modal-a100-40", "modal-a100-80"]
    )
    for wid in preferred_order:
        if wid in enabled:
            return wid
    return enabled[0]


def _run_modal_infer_sync(worker_id: str, job: dict[str, Any]) -> dict[str, Any]:
    import modal

    spec = MODAL_GPU_CATALOG[worker_id]
    cls = modal.Cls.from_name(MODAL_APP_NAME, spec["cls_name"])

    input_bytes: list[bytes] = []
    for aid in job.get("input_asset_ids") or []:
        asset = get_asset(aid)
        if asset and Path(asset["local_path"]).exists():
            input_bytes.append(Path(asset["local_path"]).read_bytes())

    return cls().infer.remote(
        task_type=job["task_type"],
        model_id=job["model_id"],
        prompt=job["prompt"],
        negative_prompt=job.get("negative_prompt") or "",
        params=job.get("params") or {},
        input_images_bytes=input_bytes,
    )


async def run_modal_job_async(job: dict[str, Any], worker_id: str) -> None:
    spec = MODAL_GPU_CATALOG[worker_id]
    job_id = job["job_id"]
    update_job(
        job_id,
        assigned_worker_id=worker_id,
        status="loading_model",
        started_at=utc_now_iso(),
        progress=15,
        stage_text=f"正在云端弹性唤醒 {spec['gpu_name']}（首次冷启动约 30–90 秒）...",
    )
    try:
        # Run blocking modal .remote() inside thread pool while updating smooth heartbeat progress
        task = asyncio.create_task(asyncio.to_thread(_run_modal_infer_sync, worker_id, job))
        pct = 20
        while not task.done():
            await asyncio.sleep(3.0)
            if not task.done():
                pct = min(88, pct + 4)
                stage = (
                    f"正在加载权重至 {spec['gpu_name']}..."
                    if pct < 45
                    else f"{spec['gpu_name']} 正在云端推理渲染中..."
                )
                update_job(job_id, status="running", progress=pct, stage_text=stage)

        res = await task
        update_job(job_id, status="uploading", progress=94, stage_text="云端生成完毕，正在持久化保存作品...")

        asset = save_studio_output(
            job=job,
            filename=res["filename"],
            content=res["data"],
            media_type=res["media_type"],
            width=res.get("width"),
            height=res.get("height"),
            duration_sec=res.get("duration_sec"),
            is_demo=False,
        )
        elapsed = res.get("elapsed_sec")
        update_job(
            job_id,
            status="completed",
            progress=100,
            stage_text=f"生成完成（{res.get('gpu_name', spec['gpu_name'])} · 用时 {elapsed}s）",
            output_asset_id=asset["asset_id"],
            finished_at=utc_now_iso(),
        )
    except Exception as exc:
        err = f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
        update_job(
            job_id,
            status="failed",
            stage_text="云端推理失败",
            error_message=err,
            finished_at=utc_now_iso(),
        )


async def run_modal_command_async(command_id: str, worker_id: str, action: str, model_id: str | None) -> None:
    import modal

    try:
        if action == "refresh_inventory":
            update_command(command_id, "running", 25, "正在查询 Modal 云盘模型清单...")
            state = await asyncio.to_thread(probe_modal_deployment_sync)
            if state.get("deployed"):
                mods = state.get("volume_models") or []
                update_command(command_id, "completed", 100, f"同步成功：Modal 云盘已就绪 {len(mods)} 套模型")
            else:
                update_command(command_id, "failed", 0, state.get("last_error") or "未检测到 Modal 应用部署")

        elif action == "download_model" and model_id:
            update_command(
                command_id,
                "running",
                15,
                f"正在 Modal CPU 节点（0 GPU 费用）高速拉取 {model_id} 至云盘，约需 1–3 分钟...",
            )

            def _dl():
                fn = modal.Function.from_name(MODAL_APP_NAME, "download_model_to_volume")
                return fn.remote(model_id)

            res = await asyncio.to_thread(_dl)
            save_modal_state(
                {
                    "deployed": True,
                    "volume_models": list(res.get("installed_models") or []),
                    "volume_sizes_gb": dict(res.get("sizes_gb") or {}),
                    "last_checked_at": utc_now_iso(),
                    "last_error": None,
                }
            )
            update_command(
                command_id,
                "completed",
                100,
                f"拉取完成：{model_id} ({res.get('gb')} GiB，用时 {res.get('elapsed_sec')}s)",
            )

        elif action == "load_model" and model_id and worker_id in MODAL_GPU_CATALOG:
            spec = MODAL_GPU_CATALOG[worker_id]
            update_command(command_id, "running", 20, f"正在预热 {spec['gpu_name']} 并加载 {model_id}...")

            def _warm():
                cls = modal.Cls.from_name(MODAL_APP_NAME, spec["cls_name"])
                return cls().warmup.remote(model_id)

            res = await asyncio.to_thread(_warm)
            update_command(
                command_id,
                "completed",
                100,
                f"预热就绪：{res.get('gpu_name')} 已加载 {model_id}（{res.get('placement_mode')}，用时 {res.get('elapsed_sec')}s）",
            )
        elif action == "unload_model":
            update_command(command_id, "completed", 100, "Modal Serverless 空闲 90 秒后会自动缩容归零，无需手动释放显存。")
        else:
            update_command(command_id, "failed", 0, f"不支持的指令：{action}")
    except Exception as exc:
        traceback.print_exc()
        update_command(command_id, "failed", 0, f"执行失败：{type(exc).__name__}: {exc}")
