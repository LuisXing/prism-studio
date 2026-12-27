# -*- coding: utf-8 -*-
"""Prism Studio — Colab / Remote GPU Outbound Worker.

Run inside Google Colab (or any Linux GPU host) to attach GPU compute to Prism Studio
Control Plane without exposing inbound Colab ports or tunnels.
"""
from __future__ import annotations

import datetime as dt
import gc
import inspect
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from typing import Any

import requests
from PIL import Image

DRIVE_ROOT = Path(os.environ.get("PRISM_COLAB_DRIVE_ROOT", "/content/drive/MyDrive"))
HEADLESS_MODE = os.environ.get("PRISM_HEADLESS_MODE", "").strip().lower() in ("1", "true", "yes")
LOCAL_SSD_ROOT = Path(os.environ.get("PRISM_LOCAL_SSD_ROOT", "/content/local_models"))
LOCAL_FALLBACK_ROOT = Path(os.environ.get("PRISM_LOCAL_ROOT", "/content/prism_runtime"))

MODELS_ROOT = DRIVE_ROOT / "AI_models"
WEIGHTS_ROOT = MODELS_ROOT / "weights"
MARKERS_ROOT = MODELS_ROOT / "markers"
HF_HOME_DIR = MODELS_ROOT / "hf_home"
OUTPUTS_ROOT = DRIVE_ROOT / "AI_outputs" / "prism_studio" / "outputs"

# Mirrors backend/catalog.py model registry for autonomous Drive inspection
KNOWN_MODELS: dict[str, dict[str, Any]] = {
    "qwen-image-2.1-uncensored": {
        "pipeline_kind": "qwen_image_21_uncensored",
        "repo_id": "Qwen/Qwen-Image-2.1",
        "headless_full_repo_id": "hletrd/Qwen-Image-2.1-Uncensored",
        "headless_dir_name": "Qwen-Image-2.1-Uncensored-Full",
        "est_headless_gb": 30.8,
        "extra_repo_id": "hletrd/Qwen-Image-2.1-Uncensored",
        "local_dir_name": "Qwen-Image-2.1",
        "extra_dir_name": "Qwen-Image-2.1-Uncensored-TE",
        "extra_allow_patterns": ["text_encoder/*"],
    },
    "qwen-image-2.1-official": {
        "pipeline_kind": "qwen_image_21_official",
        "repo_id": "Qwen/Qwen-Image-2.1",
        "est_headless_gb": 30.9,
        "extra_repo_id": None,
        "local_dir_name": "Qwen-Image-2.1",
        "extra_dir_name": None,
    },
    "flux-1-schnell": {
        "pipeline_kind": "flux_schnell",
        "repo_id": "black-forest-labs/FLUX.1-schnell",
        "est_headless_gb": 31.4,
        "extra_repo_id": None,
        "local_dir_name": "FLUX.1-schnell",
        "extra_dir_name": None,
        # Skip 22.5 GB duplicate root standalone flux1-schnell.safetensors / ae.safetensors
        "allow_patterns": [
            "model_index.json",
            "transformer/*",
            "text_encoder/*",
            "text_encoder_2/*",
            "vae/*",
            "tokenizer/*",
            "tokenizer_2/*",
            "scheduler/*",
        ],
    },
    "wan2.1-t2v-1.3b": {
        "pipeline_kind": "wan_t2v",
        "repo_id": "Wan-AI/Wan2.1-T2V-1.3B-Diffusers",
        "est_headless_gb": 27.0,
        "extra_repo_id": None,
        "local_dir_name": "Wan2.1-T2V-1.3B-Diffusers",
        "extra_dir_name": None,
    },
    "ltx-video": {
        "pipeline_kind": "ltx_video",
        "repo_id": "Lightricks/LTX-Video",
        "est_headless_gb": 26.5,
        "extra_repo_id": None,
        "local_dir_name": "LTX-Video",
        "extra_dir_name": None,
        # CRITICAL: Lightricks/LTX-Video root holds ~210 GB of standalone ComfyUI checkpoints!
        # Only pull the ~26.5 GB Diffusers pipeline folders.
        "allow_patterns": [
            "model_index.json",
            "transformer/*",
            "text_encoder/*",
            "vae/*",
            "tokenizer/*",
            "scheduler/*",
        ],
    },
    "wan2.1-i2v-14b-480p": {
        "pipeline_kind": "wan_i2v",
        "repo_id": "Wan-AI/Wan2.1-I2V-14B-480P-Diffusers",
        "est_headless_gb": 83.9,
        "extra_repo_id": None,
        "local_dir_name": "Wan2.1-I2V-14B-480P-Diffusers",
        "extra_dir_name": None,
    },
    "minimax-h3": {
        "pipeline_kind": "minimax_h3",
        "repo_id": "MiniMaxAI/MiniMax-H3",
        # Skip official censored 62.1GB text_encoder/*; pull full 64-layer abliterated Qwen3-VL-32B instead!
        # (MiniMaxH3 encoders.py requires num_hidden_layers > 50 so 50-layer truncated encoders fail pre-norm check.)
        "est_headless_gb": 72.0,
        "extra_repo_id": "huihui-ai/Huihui-Qwen3-VL-32B-Instruct-abliterated",
        "extra_est_gb": 62.1,
        "local_dir_name": "MiniMax-H3",
        "extra_dir_name": "Huihui-Qwen3-VL-32B-Instruct-abliterated",
        "allow_patterns": [
            "model_index.json",
            "modular_model_index.json",
            "transformer/*",
            "vae/*",
            "audio_vae/*",
            "tokenizer/*",
            "processor/*",
            "scheduler/*",
            "audio_scheduler/*",
        ],
    },
    "qwen3-8b-uncensored": {
        "pipeline_kind": "llm_chat",
        "llm_tier": "standard",
        "repo_id": "huihui-ai/Huihui-Qwen3-8B-abliterated-v2",
        "est_headless_gb": 15.3,
        "extra_repo_id": None,
        "local_dir_name": "Huihui-Qwen3-8B-abliterated-v2",
        "extra_dir_name": None,
    },
    "qwen3.8-27b-uncensored": {
        "pipeline_kind": "llm_chat",
        "llm_tier": "flagship",
        "repo_id": "huihui-ai/Huihui-Qwen3.8-27B-abliterated",
        "est_headless_gb": 51.8,
        "extra_repo_id": None,
        "local_dir_name": "Huihui-Qwen3.8-27B-abliterated",
        "extra_dir_name": None,
    },
}


def is_drive_mounted() -> bool:
    return DRIVE_ROOT.exists() and not HEADLESS_MODE


def active_outputs_root() -> Path:
    if is_drive_mounted():
        return OUTPUTS_ROOT
    p = LOCAL_FALLBACK_ROOT / "outputs"
    p.mkdir(parents=True, exist_ok=True)
    return p


def setup_drive_env() -> None:
    if is_drive_mounted():
        for p in (MODELS_ROOT, WEIGHTS_ROOT, MARKERS_ROOT, HF_HOME_DIR, OUTPUTS_ROOT):
            p.mkdir(parents=True, exist_ok=True)
        os.environ["HF_HOME"] = str(HF_HOME_DIR)
        os.environ["HF_HUB_CACHE"] = str(HF_HOME_DIR / "hub")
        os.environ["HUGGINGFACE_HUB_CACHE"] = str(HF_HOME_DIR / "hub")
    else:
        hf_local = LOCAL_FALLBACK_ROOT / "hf_home"
        for p in (LOCAL_SSD_ROOT, LOCAL_FALLBACK_ROOT, hf_local, active_outputs_root()):
            p.mkdir(parents=True, exist_ok=True)
        os.environ["HF_HOME"] = str(hf_local)
        os.environ["HF_HUB_CACHE"] = str(hf_local / "hub")
        os.environ["HUGGINGFACE_HUB_CACHE"] = str(hf_local / "hub")
        os.environ["HF_XET_HIGH_PERFORMANCE"] = "1"
        os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"


def probe_gpu_stats() -> dict[str, Any]:
    gpu_name = "CPU Only (未检测到 CUDA)"
    vram_total_mb = 0
    vram_used_mb = 0
    gpu_class = "cpu"

    try:
        out = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=name,memory.total,memory.used",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=15,
        ).strip()
        if out:
            line = out.splitlines()[0]
            parts = [p.strip() for p in line.split(",")]
            gpu_name = parts[0]
            vram_total_mb = int(float(parts[1]))
            vram_used_mb = int(float(parts[2]))
            gb = vram_total_mb / 1024.0
            nl = gpu_name.lower()
            if "a100" in nl and gb >= 70:
                gpu_class = "a100-80"
            elif "a100" in nl:
                gpu_class = "a100-40"
            elif "h100" in nl:
                gpu_class = "h100"
            elif "l4" in nl or (20 <= gb < 30):
                gpu_class = "l4-24"
            elif "t4" in nl or (12 <= gb < 20):
                gpu_class = "t4-16"
            else:
                gpu_class = f"gpu-{int(gb)}g"
    except Exception:
        pass

    ram_total_mb = 0
    try:
        import psutil

        ram_total_mb = int(psutil.virtual_memory().total / (1024 * 1024))
    except Exception:
        pass

    drive_free_gb = None
    try:
        if DRIVE_ROOT.exists():
            drive_free_gb = round(shutil.disk_usage(str(DRIVE_ROOT)).free / (1024**3), 2)
    except Exception:
        pass

    return {
        "gpu_name": gpu_name,
        "gpu_class": gpu_class,
        "vram_total_mb": vram_total_mb,
        "vram_used_mb": vram_used_mb,
        "ram_total_mb": ram_total_mb,
        "drive_free_gb": drive_free_gb,
    }


def dir_size_bytes(path: Path, exclude_hf_cache: bool = False) -> int:
    total = 0
    cache_total = 0
    if not path.exists():
        return 0
    for root, dirs, files in os.walk(path):
        is_cache = ".cache" in Path(root).parts
        if exclude_hf_cache and is_cache:
            for fn in files:
                try:
                    cache_total += (Path(root) / fn).stat().st_size
                except OSError:
                    pass
            continue
        for fn in files:
            try:
                total += (Path(root) / fn).stat().st_size
            except OSError:
                pass
    # During HuggingFace snapshot_download, blobs land in .cache first and get moved/linked into root.
    # Take max(finalized, cache) instead of summing both so GB progress never double-counts to 200%!
    return max(total, cache_total) if exclude_hf_cache else total


def scan_installed_models() -> list[str]:
    ready: list[str] = []
    roots = [WEIGHTS_ROOT, LOCAL_SSD_ROOT] if is_drive_mounted() else [LOCAL_SSD_ROOT]
    for mid, spec in KNOWN_MODELS.items():
        hdir = spec.get("headless_dir_name")
        if hdir and any((r / hdir).exists() and any((r / hdir).iterdir()) for r in roots):
            ready.append(mid)
            continue
        base_ok = any((r / spec["local_dir_name"]).exists() and any((r / spec["local_dir_name"]).iterdir()) for r in roots)
        if not base_ok:
            continue
        if spec.get("extra_dir_name"):
            extra_ok = any((r / spec["extra_dir_name"]).exists() and any((r / spec["extra_dir_name"]).iterdir()) for r in roots)
            if not extra_ok:
                continue
        ready.append(mid)
    return ready


def _download_drive_folder_parallel(
    access_token: str,
    folder_name: str,
    dest_dir: Path,
    report_fn=None,
) -> bool:
    """Download MyDrive/AI_models/weights/<folder_name> via Drive REST API (8 threads)."""
    from concurrent.futures import ThreadPoolExecutor

    headers = {"Authorization": f"Bearer {access_token}"}
    base = "https://www.googleapis.com/drive/v3/files"

    def _find_child(name: str, parent_id: str) -> str | None:
        q = f"name = '{name}' and '{parent_id}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        r = requests.get(base, params={"q": q, "fields": "files(id,name)", "pageSize": 5}, headers=headers, timeout=20)
        if r.status_code != 200:
            return None
        files = r.json().get("files") or []
        return files[0]["id"] if files else None

    ai_id = _find_child("AI_models", "root")
    if not ai_id:
        return False
    w_id = _find_child("weights", ai_id)
    if not w_id:
        return False
    target_id = _find_child(folder_name, w_id)
    if not target_id:
        return False

    tasks: list[tuple[str, Path, int]] = []

    def _walk(fid: str, local_base: Path) -> None:
        page_token = None
        while True:
            params: dict[str, Any] = {
                "q": f"'{fid}' in parents and trashed = false",
                "fields": "nextPageToken,files(id,name,mimeType,size)",
                "pageSize": 1000,
            }
            if page_token:
                params["pageToken"] = page_token
            r = requests.get(base, params=params, headers=headers, timeout=25)
            r.raise_for_status()
            data = r.json()
            for item in data.get("files") or []:
                nm = item["name"]
                if nm == ".cache":
                    continue
                if item.get("mimeType") == "application/vnd.google-apps.folder":
                    _walk(item["id"], local_base / nm)
                else:
                    tasks.append((item["id"], local_base / nm, int(item.get("size") or 0)))
            page_token = data.get("nextPageToken")
            if not page_token:
                break

    _walk(target_id, dest_dir)
    if not tasks:
        return False

    total_bytes = sum(sz for _, _, sz in tasks)
    done_bytes = [0]
    lock = threading.Lock()
    if report_fn:
        report_fn(f"正在通过 Google 内部高速通道拉取 {folder_name} ({total_bytes / (1024**3):.1f} GB)...")

    def _fetch_one(item: tuple[str, Path, int]) -> None:
        file_id, out_path, expected_sz = item
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.exists() and expected_sz > 0 and out_path.stat().st_size == expected_sz:
            with lock:
                done_bytes[0] += expected_sz
            return
        tmp = out_path.with_suffix(out_path.suffix + ".part")
        with requests.get(f"{base}/{file_id}", params={"alt": "media"}, headers=headers, stream=True, timeout=300) as r:
            r.raise_for_status()
            with tmp.open("wb") as f:
                for chunk in r.iter_content(chunk_size=4 * 1024 * 1024):
                    if chunk:
                        f.write(chunk)
                        with lock:
                            done_bytes[0] += len(chunk)
        tmp.replace(out_path)

    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = [pool.submit(_fetch_one, t) for t in tasks]
        last_log = 0.0
        while any(not f.done() for f in futs):
            now = time.time()
            if report_fn and total_bytes > 0 and now - last_log > 4.0:
                gb_done = done_bytes[0] / (1024**3)
                gb_tot = total_bytes / (1024**3)
                report_fn(f"正在高速拉取 {folder_name}：{gb_done:.1f} / {gb_tot:.1f} GB")
                last_log = now
            time.sleep(0.5)
        for f in futs:
            f.result()

    return True


def maybe_stage_to_local_ssd(
    src: Path,
    dest_name: str,
    report_fn=None,
    skip_subdirs: set[str] | None = None,
) -> Path:
    """Copy Drive weights to Colab local NVMe SSD when space allows, optionally skipping unused subfolders (e.g. official text_encoder)."""
    dest = LOCAL_SSD_ROOT / dest_name
    skip = set(skip_subdirs or set())

    def _effective_size(root_dir: Path) -> int:
        total = 0
        if not root_dir.exists():
            return 0
        for r, dirs, files in os.walk(root_dir):
            rel = Path(r).relative_to(root_dir)
            if rel == Path("."):
                dirs[:] = [d for d in dirs if d != ".cache" and d not in skip]
            else:
                dirs[:] = [d for d in dirs if d != ".cache"]
            for fn in files:
                try:
                    total += (Path(r) / fn).stat().st_size
                except OSError:
                    pass
        return total

    need = _effective_size(src)
    if need <= 0:
        raise RuntimeError(f"模型目录为空：{src}")
    free = shutil.disk_usage("/content").free if Path("/content").exists() else 0
    if free < need + 6 * (1024**3):
        if report_fn:
            report_fn("本地盘余量不足，直接从 Google 云盘加载模型（首次略慢）")
        return src

    if dest.exists():
        existing = _effective_size(dest)
        if existing >= int(need * 0.98):
            return dest
        shutil.rmtree(dest, ignore_errors=True)

    dest.parent.mkdir(parents=True, exist_ok=True)
    if report_fn:
        report_fn(f"正在将权重缓存至 Colab 本地高速盘 ({need / (1024**3):.1f} GB)...")

    src_resolved = src.resolve()

    def _ignore(directory: str, names: list[str]) -> list[str]:
        p = Path(directory).resolve()
        ignored = [n for n in names if n == ".cache"]
        if p == src_resolved and skip:
            ignored.extend([n for n in names if n in skip])
        return ignored

    shutil.copytree(src, dest, ignore=_ignore, dirs_exist_ok=False)
    return dest


def _from_pretrained_bf16(cls, path: str, **extra_kwargs):
    import torch

    try:
        return cls.from_pretrained(path, torch_dtype=torch.bfloat16, local_files_only=True, **extra_kwargs)
    except TypeError:
        return cls.from_pretrained(path, dtype=torch.bfloat16, local_files_only=True, **extra_kwargs)


def _apply_vram_placement(pipe, vram_total_mb: int, prefer_full_gpu_gb: float = 65.0) -> str:
    vram_gb = vram_total_mb / 1024.0
    if vram_gb >= prefer_full_gpu_gb:
        pipe.to("cuda")
        return "full_gpu"
    if hasattr(pipe, "enable_model_cpu_offload"):
        pipe.enable_model_cpu_offload()
        return "cpu_offload"
    pipe.to("cuda")
    return "cuda_fallback"


def _filter_supported_kwargs(callable_obj, kwargs: dict[str, Any]) -> dict[str, Any]:
    sig = inspect.signature(callable_obj)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if has_var_kw:
        return kwargs
    return {k: v for k, v in kwargs.items() if k in sig.parameters}


class _JobCancelled(Exception):
    """Raised immediately inside worker when user cancels an active job."""


class _LoadingAborted(Exception):
    """Raised immediately inside worker when user aborts/overrides a standalone model load."""


class PrismColabWorker:
    def __init__(
        self,
        control_plane_url: str,
        worker_token: str,
        worker_name: str = "Colab-A100-主节点",
        provider: str = "colab",
        poll_interval: float = 2.5,
        quantize_8bit: bool = True,
    ) -> None:
        self.base_url = control_plane_url.rstrip("/")
        self.token = worker_token.strip()
        self.worker_name = worker_name
        self.provider = provider
        self.poll_interval = poll_interval
        self.quantize_8bit = quantize_8bit
        self.worker_id = f"{provider}_{socket.gethostname()[:16]}_{abs(hash(worker_name)) % 10000:04d}"

        self.session = requests.Session()
        self.session.headers.update({"X-Worker-Token": self.token})

        self.loaded_model_id: str | None = None
        self.loading_model_id: str | None = None
        self.loaded_pipeline_kind: str | None = None
        self.pipe: Any = None
        self.aux_pipe: Any = None  # e.g., I2V variant when LTX supports both
        self.components_manager: Any = None  # e.g., diffusers ComponentsManager for MiniMax-H3
        self.llm_tokenizer: Any = None
        self.llm_precision_mode: str = ""
        self.status = "online"
        self.status_message = "就绪，等待前端任务"
        self.current_job_id: str | None = None
        self._cancelled_jobs: set[str] = set()
        self._abort_loading_flag: bool = False

    def _is_cancelled(self, job_id: str | None) -> bool:
        return bool(job_id and job_id in self._cancelled_jobs)

    def _check_cancelled(self, job_id: str | None) -> None:
        if self._is_cancelled(job_id):
            raise _JobCancelled(f"Job {job_id} cancelled by user")

    def _check_abort_current_load(self) -> None:
        if self.current_job_id and self._is_cancelled(self.current_job_id):
            raise _JobCancelled(f"Job {self.current_job_id} cancelled by user")
        if not self.current_job_id and self._abort_loading_flag:
            raise _LoadingAborted("Model loading aborted by user command or newer task")

    def _payload(self) -> dict[str, Any]:
        hw = probe_gpu_stats()
        return {
            "worker_id": self.worker_id,
            "name": self.worker_name,
            "provider": self.provider,
            **hw,
            "loaded_model_id": self.loaded_model_id,
            "loading_model_id": self.loading_model_id,
            "installed_models": scan_installed_models(),
            "supported_tasks": ["t2i", "i2i", "t2v", "i2v", "chat"],
            "status": self.status,
            "status_message": self.status_message,
            "current_job_id": self.current_job_id,
        }

    def register(self) -> None:
        resp = self.session.post(f"{self.base_url}/api/worker/register", json=self._payload(), timeout=20)
        resp.raise_for_status()
        print(f"[PrismWorker] 注册成功 -> {self.base_url} (worker_id={self.worker_id})")

    def unload_model(self) -> None:
        if self.components_manager is not None:
            try:
                if hasattr(self.components_manager, "offload_all"):
                    self.components_manager.offload_all()
            except Exception:
                pass
            del self.components_manager
            self.components_manager = None
        if self.pipe is not None:
            del self.pipe
            self.pipe = None
        if self.aux_pipe is not None:
            del self.aux_pipe
            self.aux_pipe = None
        if self.llm_tokenizer is not None:
            del self.llm_tokenizer
            self.llm_tokenizer = None
        self.llm_precision_mode = ""
        self.loaded_model_id = None
        self.loaded_pipeline_kind = None
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
                torch.cuda.ipc_collect()
        except Exception:
            pass
        self.status_message = "显存已释放，等待任务"

    def _fetch_drive_access_token(self) -> str | None:
        try:
            r = self.session.get(f"{self.base_url}/api/worker/drive-token", timeout=15)
            if r.status_code == 200:
                return r.json().get("access_token")
        except Exception:
            pass
        return None

    def _hf_download_with_progress(
        self,
        repo_id: str,
        local_dest: Path,
        *,
        allow_patterns: list[str] | None = None,
        ignore_patterns: list[str] | None = None,
        est_gb: float = 0.0,
        report_fn=None,
    ) -> None:
        """Run snapshot_download inside a killable child process so user cancellation aborts in <2s."""
        os.environ["HF_XET_HIGH_PERFORMANCE"] = "1"
        os.environ["HF_HUB_ENABLE_HF_TRANSFER"] = "1"
        local_dest.mkdir(parents=True, exist_ok=True)

        self._check_abort_current_load()

        dl_kwargs: dict[str, Any] = {
            "repo_id": repo_id,
            "local_dir": str(local_dest),
            "max_workers": 16,
        }
        if allow_patterns:
            dl_kwargs["allow_patterns"] = allow_patterns
        if ignore_patterns:
            dl_kwargs["ignore_patterns"] = ignore_patterns

        child_code = (
            "import json, os, sys; "
            "from huggingface_hub import snapshot_download; "
            "os.environ['HF_XET_HIGH_PERFORMANCE']='1'; "
            "os.environ['HF_HUB_ENABLE_HF_TRANSFER']='1'; "
            "kw = json.loads(sys.argv[1]); "
            "snapshot_download(**kw)"
        )
        proc = subprocess.Popen(
            [sys.executable, "-c", child_code, json.dumps(dl_kwargs)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )

        start_ts = time.time()
        start_bytes = dir_size_bytes(local_dest, exclude_hf_cache=True)
        last_report_ts = 0.0

        def _kill_child() -> None:
            if proc.poll() is None:
                try:
                    proc.terminate()
                    proc.wait(timeout=2.0)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=2.0)
                    except Exception:
                        pass

        try:
            while proc.poll() is None:
                self._check_abort_current_load()
                now = time.time()
                if report_fn and (now - last_report_ts) >= 2.0:
                    cur = dir_size_bytes(local_dest, exclude_hf_cache=True)
                    elapsed = max(1.0, now - start_ts)
                    speed_mbs = max(0.0, (cur - start_bytes) / (1024**2) / elapsed)
                    gb = cur / (1024**3)
                    try:
                        if est_gb > 0:
                            display_gb = min(gb, est_gb) if gb > est_gb * 1.05 else gb
                            report_fn(
                                f"正在通过 Xet 极速通道拉取 {repo_id.split('/')[-1]}：{display_gb:.1f} / {est_gb:.1f} GB ({speed_mbs:.0f} MB/s)"
                            )
                        else:
                            report_fn(
                                f"正在通过 Xet 极速通道拉取 {repo_id.split('/')[-1]}：{gb:.1f} GB ({speed_mbs:.0f} MB/s)"
                            )
                    except (_JobCancelled, _LoadingAborted):
                        _kill_child()
                        raise
                    last_report_ts = now
                time.sleep(0.5)

            _, stderr_txt = proc.communicate(timeout=5)
            if proc.returncode != 0:
                tail = (stderr_txt or "").strip().splitlines()[-3:]
                raise RuntimeError(f"snapshot_download 退出码 {proc.returncode}: {' | '.join(tail)}")
        except (_JobCancelled, _LoadingAborted):
            _kill_child()
            raise
        except Exception:
            _kill_child()
            raise

    def _ensure_local_disk_space(
        self,
        needed_gb: float,
        protect_dir_names: set[str],
        report_fn=None,
    ) -> None:
        """Evict oldest cached model folders from ephemeral /content/prism_models_ssd when disk is tight."""
        if needed_gb <= 0:
            return
        LOCAL_SSD_ROOT.mkdir(parents=True, exist_ok=True)
        min_free_gb = needed_gb + 10.0
        free_gb = shutil.disk_usage(str(LOCAL_SSD_ROOT)).free / (1024**3)
        if free_gb >= min_free_gb:
            return

        candidates = [
            p
            for p in LOCAL_SSD_ROOT.iterdir()
            if p.is_dir() and p.name not in protect_dir_names
        ]
        candidates.sort(key=lambda p: p.stat().st_mtime)
        for old_dir in candidates:
            if free_gb >= min_free_gb:
                break
            sz_gb = dir_size_bytes(old_dir) / (1024**3)
            if report_fn:
                report_fn(
                    f"本地临时盘剩余 {free_gb:.1f} GB，正在自动清理旧模型缓存 {old_dir.name} ({sz_gb:.1f} GB)..."
                )
            shutil.rmtree(old_dir, ignore_errors=True)
            free_gb = shutil.disk_usage(str(LOCAL_SSD_ROOT)).free / (1024**3)

        # Also prune stale HF hub cache if disk is still below required threshold
        if free_gb < min_free_gb:
            hf_hub = LOCAL_FALLBACK_ROOT / "hf_home" / "hub"
            if hf_hub.exists():
                shutil.rmtree(hf_hub, ignore_errors=True)
                hf_hub.mkdir(parents=True, exist_ok=True)
                free_gb = shutil.disk_usage(str(LOCAL_SSD_ROOT)).free / (1024**3)

        if free_gb < needed_gb * 0.9:
            raise RuntimeError(
                f"当前显卡实例临时磁盘仅剩 {free_gb:.1f} GB，不足以存放该模型（约需 {needed_gb:.1f} GB）。"
                "建议切换到 A100 高配实例，或先使用体量更小的模型（如 Wan2.1 / LTX-Video）。"
            )

    def _ensure_weight_dir(
        self,
        local_dir_name: str,
        repo_id: str,
        allow_patterns: list[str] | None = None,
        ignore_patterns: list[str] | None = None,
        skip_drive_subdirs: set[str] | None = None,
        protect_dir_names: set[str] | None = None,
        est_gb: float = 0.0,
        report_fn=None,
    ) -> Path:
        """Resolve model directory: mounted Drive -> local NVMe cache -> HuggingFace Xet fast pull -> Drive API fallback."""
        if is_drive_mounted():
            drive_src = WEIGHTS_ROOT / local_dir_name
            if drive_src.exists() and any(drive_src.iterdir()):
                dest_tag = f"{local_dir_name}__note" if skip_drive_subdirs else local_dir_name
                return maybe_stage_to_local_ssd(
                    drive_src, dest_tag, report_fn=report_fn, skip_subdirs=skip_drive_subdirs
                )

        local_dest = LOCAL_SSD_ROOT / local_dir_name
        ready_flag = local_dest / ".prism_ready"
        if ready_flag.exists() and local_dest.exists() and any(local_dest.iterdir()):
            return local_dest

        # Ensure ephemeral NVMe SSD has room before starting a massive (e.g. 134 GB MiniMax-H3) pull
        existing_gb = dir_size_bytes(local_dest) / (1024**3) if local_dest.exists() else 0.0
        remaining_gb = max(0.0, est_gb - existing_gb)
        if remaining_gb > 2.0:
            protected = {local_dir_name} | (protect_dir_names or set())
            self._ensure_local_disk_space(remaining_gb, protected, report_fn=report_fn)

        # Headless mode: HuggingFace Rust Xet (300-1000 MB/s on GCP) FIRST — 10x faster than Drive REST API (~45 MB/s)!
        try:
            if report_fn:
                report_fn(f"正在连接 HuggingFace Xet 极速通道拉取 {repo_id.split('/')[-1]}...")
            self._hf_download_with_progress(
                repo_id,
                local_dest,
                allow_patterns=allow_patterns,
                ignore_patterns=ignore_patterns,
                est_gb=est_gb,
                report_fn=report_fn,
            )
            ready_flag.write_text("huggingface_xet", encoding="utf-8")
            return local_dest
        except (_JobCancelled, _LoadingAborted):
            raise
        except Exception as exc:
            print(f"[PrismWorker] HuggingFace 极速拉取失败，回退至 Google Drive API ({local_dir_name})：{exc}")

        # Fallback: user's Google Drive via REST API (handles gated/private models like FLUX.1-schnell)
        tok = self._fetch_drive_access_token()
        if tok:
            ok = _download_drive_folder_parallel(tok, local_dir_name, local_dest, report_fn=report_fn)
            if ok:
                ready_flag.write_text("drive_api", encoding="utf-8")
                return local_dest

        raise RuntimeError(f"无法获取模型 {repo_id}：HuggingFace 与 Google Drive 均拉取失败。")

    def load_model(self, model_id: str, progress_cb=None) -> None:
        if self.loaded_model_id == model_id and self.pipe is not None:
            return
        if model_id not in KNOWN_MODELS:
            raise RuntimeError(f"未知模型 ID：{model_id}")

        spec = KNOWN_MODELS[model_id]
        if is_drive_mounted():
            base_drive = WEIGHTS_ROOT / spec["local_dir_name"]
            if not base_drive.exists():
                raise RuntimeError(f"云盘缺少模型权重 {base_drive}，请先在前端点击「Colab 拉取」下载该模型。")

        self._abort_loading_flag = False
        self.loading_model_id = model_id
        self.status = "loading"
        self.status_message = f"正在切换模型：{model_id}"
        self.unload_model()

        try:
            self._load_model_inner(model_id, spec, progress_cb=progress_cb)
        except (_JobCancelled, _LoadingAborted):
            self.unload_model()
            self.status = "online"
            self.status_message = "已中止模型加载，显存已释放"
            self._abort_loading_flag = False
            raise
        finally:
            self.loading_model_id = None

    def _load_model_inner(self, model_id: str, spec: dict[str, Any], progress_cb=None) -> None:
        hw = probe_gpu_stats()
        vram_mb = hw["vram_total_mb"]

        def _say(msg: str, pct: int = 20):
            self._check_abort_current_load()
            self.status_message = msg
            if progress_cb:
                progress_cb(pct, msg)
            print(f"[PrismWorker] {msg}")

        kind = spec["pipeline_kind"]
        # Fast path: in headless mode for Qwen-Image-2.1 Uncensored, pull the unified repo directly (30.8GB vs 47.2GB — saves 16.3GB!)
        use_unified_headless = (
            not is_drive_mounted()
            and kind == "qwen_image_21_uncensored"
            and bool(spec.get("headless_full_repo_id"))
        )

        if use_unified_headless:
            try:
                base_load_dir = self._ensure_weight_dir(
                    spec["headless_dir_name"],
                    spec["headless_full_repo_id"],
                    ignore_patterns=["*.png", "*.tsv", "BENCHMARKS.md", "MANIFEST"],
                    est_gb=float(spec.get("est_headless_gb") or 30.8),
                    report_fn=lambda m: _say(m, 30),
                )
            except (_JobCancelled, _LoadingAborted):
                raise
            except Exception:
                use_unified_headless = False

        if not use_unified_headless:
            # Even with Drive mounted, skip copying unused 16.3GB official text_encoder when loading uncensored!
            skip_subs = {"text_encoder"} if kind == "qwen_image_21_uncensored" else None
            base_load_dir = self._ensure_weight_dir(
                spec["local_dir_name"],
                spec["repo_id"],
                allow_patterns=spec.get("allow_patterns"),
                ignore_patterns=["text_encoder/*"] if kind == "qwen_image_21_uncensored" else None,
                skip_drive_subdirs=skip_subs,
                est_gb=14.6 if kind == "qwen_image_21_uncensored" else float(spec.get("est_headless_gb") or 0.0),
                report_fn=lambda m: _say(m, 25),
            )

        if kind in ("qwen_image_21_uncensored", "qwen_image_21_official"):
            vram_gb = vram_mb / 1024.0
            if 0 < vram_gb < 20.0:
                raise RuntimeError(
                    f"当前显卡显存仅 {vram_gb:.1f} GB（如 T4 16GB），Qwen-Image-2.1 最低需要 L4 (24GB) 或 A100 (40GB/80GB)。"
                    "请在管理后台或显卡中心切换到 L4 或 A100。"
                )
            from diffusers import QwenImage21Pipeline
            from transformers import Qwen3VLForConditionalGeneration

            if kind == "qwen_image_21_uncensored" and not use_unified_headless:
                te_staged = self._ensure_weight_dir(
                    spec["extra_dir_name"],
                    spec["extra_repo_id"],
                    allow_patterns=spec.get("extra_allow_patterns"),
                    est_gb=16.3,
                    report_fn=lambda m: _say(m, 45),
                )
                te_path = te_staged / "text_encoder"
                if not te_path.exists():
                    raise RuntimeError(f"缺少去审查文本编码器目录：{te_path}")
            else:
                te_path = base_load_dir / "text_encoder"

            use_8bit = bool(self.quantize_8bit) and vram_gb < 65.0
            loaded_8bit = False
            if use_8bit:
                try:
                    import torch
                    from diffusers import BitsAndBytesConfig as DiffBnbConfig
                    from diffusers.models import QwenImage21Transformer2DModel
                    from transformers import BitsAndBytesConfig as TfBnbConfig

                    _say("正在按 BF16→8-bit 降级量化加载 Qwen3-VL 文本编码器...", 55)
                    text_encoder = Qwen3VLForConditionalGeneration.from_pretrained(
                        str(te_path),
                        quantization_config=TfBnbConfig(load_in_8bit=True),
                        torch_dtype=torch.bfloat16,
                        device_map="auto",
                        local_files_only=True,
                    )
                    _say("正在按 8-bit 量化加载 Qwen-Image-2.1 主干 Transformer...", 72)
                    transformer = QwenImage21Transformer2DModel.from_pretrained(
                        str(base_load_dir / "transformer"),
                        quantization_config=DiffBnbConfig(load_in_8bit=True),
                        torch_dtype=torch.bfloat16,
                        device_map="auto",
                        local_files_only=True,
                    )
                    _say("正在组装 Qwen-Image-2.1 8-bit 推理管道...", 88)
                    pipe = _from_pretrained_bf16(
                        QwenImage21Pipeline,
                        str(base_load_dir),
                        text_encoder=text_encoder,
                        transformer=transformer,
                    )
                    if hasattr(pipe, "vae") and pipe.vae is not None:
                        pipe.vae.to("cuda", dtype=torch.bfloat16)
                        if hasattr(pipe.vae, "enable_slicing"):
                            pipe.vae.enable_slicing()
                        if hasattr(pipe.vae, "enable_tiling"):
                            pipe.vae.enable_tiling()
                    self.pipe = pipe
                    loaded_8bit = True
                    _say("Qwen-Image-2.1 已就绪（模式：8-bit 整卡量化加速）", 100)
                except (_JobCancelled, _LoadingAborted):
                    raise
                except Exception as exc:
                    print(f"[PrismWorker] 8-bit 量化加载回退至 BF16 Offload：{exc}")

            if not loaded_8bit:
                extra_kwargs: dict[str, Any] = {}
                if kind == "qwen_image_21_uncensored" and not use_unified_headless:
                    _say("正在加载去审查 Qwen3-VL 文本编码器 (BF16)...", 60)
                    extra_kwargs["text_encoder"] = _from_pretrained_bf16(
                        Qwen3VLForConditionalGeneration, str(te_path)
                    )
                _say("正在加载 Qwen-Image-2.1 推理管道 (BF16)...", 75)
                pipe = _from_pretrained_bf16(QwenImage21Pipeline, str(base_load_dir), **extra_kwargs)
                mode = _apply_vram_placement(pipe, vram_mb, prefer_full_gpu_gb=65.0)
                if vram_gb < 36.0 and hasattr(pipe, "vae"):
                    if hasattr(pipe.vae, "enable_slicing"):
                        pipe.vae.enable_slicing()
                    if hasattr(pipe.vae, "enable_tiling"):
                        pipe.vae.enable_tiling()
                self.pipe = pipe
                _say(f"Qwen-Image-2.1 已就绪（模式：{mode}）", 100)

        elif kind == "flux_schnell":
            from diffusers import FluxPipeline

            _say("正在加载 FLUX.1-schnell 推理管道...", 65)
            pipe = _from_pretrained_bf16(FluxPipeline, str(base_load_dir))
            mode = _apply_vram_placement(pipe, vram_mb, prefer_full_gpu_gb=36.0)
            self.pipe = pipe
            _say(f"FLUX.1-schnell 已就绪（模式：{mode}）", 100)

        elif kind == "wan_t2v":
            from diffusers import WanPipeline

            _say("正在加载 Wan2.1 文生视频管道...", 65)
            pipe = _from_pretrained_bf16(WanPipeline, str(base_load_dir))
            mode = _apply_vram_placement(pipe, vram_mb, prefer_full_gpu_gb=36.0)
            self.pipe = pipe
            _say(f"Wan2.1 文生视频已就绪（模式：{mode}）", 100)

        elif kind == "wan_i2v":
            from diffusers import WanImageToVideoPipeline

            _say("正在加载 Wan2.1 14B 图生视频管道...", 65)
            pipe = _from_pretrained_bf16(WanImageToVideoPipeline, str(base_load_dir))
            mode = _apply_vram_placement(pipe, vram_mb, prefer_full_gpu_gb=68.0)
            self.pipe = pipe
            _say(f"Wan2.1 图生视频已就绪（模式：{mode}）", 100)

        elif kind == "ltx_video":
            from diffusers import LTXPipeline

            _say("正在检查 LTX-Video 分词器依赖 (sentencepiece / protobuf)...", 60)
            ltx_tok = self._load_t5_tokenizer_safe(base_load_dir / "tokenizer")
            _say("正在加载 LTX-Video 双栖视频管道...", 68)
            pipe = _from_pretrained_bf16(LTXPipeline, str(base_load_dir), tokenizer=ltx_tok)
            mode = _apply_vram_placement(pipe, vram_mb, prefer_full_gpu_gb=36.0)
            self.pipe = pipe
            _say(f"LTX-Video 已就绪（模式：{mode}）", 100)

        elif kind == "minimax_h3":
            import torch
            from diffusers import ComponentsManager, MiniMaxH3Transformer3DModel, ModularPipeline
            from diffusers.hooks import apply_group_offloading
            from transformers import Qwen3VLForConditionalGeneration

            vram_gb = vram_mb / 1024.0
            ram_gb = (hw.get("ram_total_mb") or 0) / 1024.0
            if 0 < vram_gb < 22.0:
                raise RuntimeError(
                    f"当前显卡仅 {vram_gb:.1f} GB，MiniMax-H3 去审查音画视频模型需要 A100（推荐 80GB，40GB 走 INT8 流式卸载）。请切换到 A100 节点。"
                )

            # Pull full 64-layer abliterated Qwen3-VL-32B conditioner (protecting MiniMax-H3 dir from disk eviction!)
            te_dir = self._ensure_weight_dir(
                spec["extra_dir_name"],
                spec["extra_repo_id"],
                protect_dir_names={spec["local_dir_name"]},
                est_gb=float(spec.get("extra_est_gb") or 62.1),
                report_fn=lambda m: _say(f"去审查编码器 · {m}", 42),
            )
            base_str = str(base_load_dir)
            te_str = str(te_dir)

            if vram_gb >= 68.0 and ram_gb >= 120.0:
                # Official A100-80GB / H100 recipe: full BF16 with ComponentsManager auto CPU offload + abliterated 64L encoder
                _say("正在按 A100-80GB BF16 加载去审查 64 层 Qwen3-VL-32B 文本编码器...", 54)
                manager = ComponentsManager()
                pipe = ModularPipeline.from_pretrained(base_str, components_manager=manager, local_files_only=True)
                text_encoder = Qwen3VLForConditionalGeneration.from_pretrained(
                    te_str,
                    torch_dtype=torch.bfloat16,
                    local_files_only=True,
                )
                pipe.update_components(text_encoder=text_encoder)
                _say("正在加载 MiniMax-H3 视频主干与 32kHz 音频 VAE（BF16 动态卸载）...", 72)
                pipe.load_components(
                    workflow="fl2va",
                    pretrained_model_name_or_path=base_str,
                    local_files_only=True,
                    dtype=torch.bfloat16,
                )
                manager.enable_auto_cpu_offload(device="cuda", memory_reserve_margin="12GB")
                self.components_manager = manager
                self.pipe = pipe
                _say("MiniMax-H3 去审查版已就绪（模式：A100-80GB BF16 动态卸载）", 100)
            else:
                # Official low-VRAM / A100-40GB (~85 GB RAM) recipe: INT8 TorchAO + streamed block-level group offloading,
                # with 4-bit NF4 fallback when host RAM is tighter or torchao is unavailable.
                pipe = ModularPipeline.from_pretrained(base_str, local_files_only=True)
                loaded_quant = False
                quant_mode_label = ""

                if ram_gb >= 72.0:
                    try:
                        from diffusers import TorchAoConfig
                        from torchao.quantization import Int8WeightOnlyConfig
                        from transformers import TorchAoConfig as TransformersTorchAoConfig

                        _say("正在按 A100-40GB 官方 INT8 量化加载 MiniMax-H3 Transformer (33B)...", 52)
                        transformer = MiniMaxH3Transformer3DModel.from_pretrained(
                            base_str,
                            subfolder="transformer",
                            torch_dtype=torch.bfloat16,
                            quantization_config=TorchAoConfig(
                                Int8WeightOnlyConfig(version=2),
                                modules_to_not_convert=[
                                    "proj_in",
                                    "audio_proj_in",
                                    "context_embedder",
                                    "time_embedder",
                                    "time_proj",
                                    "token_refiner",
                                    "norm_out",
                                    "proj_out",
                                    "audio_proj_out",
                                ],
                            ),
                            low_cpu_mem_usage=False,
                            local_files_only=True,
                        )
                        _say("正在按 INT8 量化加载去审查 64 层 Qwen3-VL 条件编码器 (32B)...", 70)
                        text_encoder = Qwen3VLForConditionalGeneration.from_pretrained(
                            te_str,
                            torch_dtype=torch.bfloat16,
                            quantization_config=TransformersTorchAoConfig(
                                Int8WeightOnlyConfig(version=2),
                                modules_to_not_convert=[
                                    "model.visual",
                                    "model.language_model.embed_tokens",
                                    "model.language_model.norm",
                                    "lm_head",
                                ],
                            ),
                            local_files_only=True,
                        )
                        pipe.update_components(transformer=transformer, text_encoder=text_encoder)
                        loaded_quant = True
                        quant_mode_label = "去审查 INT8 流式分块卸载"
                    except (_JobCancelled, _LoadingAborted):
                        raise
                    except Exception as exc:
                        print(f"[PrismWorker] MiniMax-H3 TorchAO INT8 加载失败，回退至 4-bit NF4：{exc}")

                if not loaded_quant:
                    from diffusers import BitsAndBytesConfig as DiffBnbConfig
                    from transformers import BitsAndBytesConfig as TfBnbConfig

                    _say("正在按 4-bit NF4 极致压缩加载 MiniMax-H3 Transformer (33B)...", 55)
                    transformer = MiniMaxH3Transformer3DModel.from_pretrained(
                        base_str,
                        subfolder="transformer",
                        quantization_config=DiffBnbConfig(
                            load_in_4bit=True,
                            bnb_4bit_quant_type="nf4",
                            bnb_4bit_compute_dtype=torch.bfloat16,
                            bnb_4bit_use_double_quant=True,
                        ),
                        torch_dtype=torch.bfloat16,
                        local_files_only=True,
                    )
                    _say("正在按 4-bit NF4 压缩加载去审查 64 层 Qwen3-VL 条件编码器...", 72)
                    text_encoder = Qwen3VLForConditionalGeneration.from_pretrained(
                        te_str,
                        quantization_config=TfBnbConfig(
                            load_in_4bit=True,
                            bnb_4bit_quant_type="nf4",
                            bnb_4bit_compute_dtype=torch.bfloat16,
                            bnb_4bit_use_double_quant=True,
                        ),
                        torch_dtype=torch.bfloat16,
                        local_files_only=True,
                    )
                    pipe.update_components(transformer=transformer, text_encoder=text_encoder)
                    quant_mode_label = "去审查 4-bit NF4 压缩卸载"

                _say("正在组装 MiniMax-H3 视频/音频 VAE 与流式卸载通道...", 86)
                pipe.load_components(
                    workflow="fl2va",
                    pretrained_model_name_or_path=base_str,
                    local_files_only=True,
                    dtype=torch.bfloat16,
                )
                pipe.transformer.requires_grad_(False)
                pipe.text_encoder.requires_grad_(False)

                use_stream = "INT8" in quant_mode_label
                offload_kw = dict(
                    onload_device=torch.device("cuda"),
                    offload_device=torch.device("cpu"),
                    use_stream=use_stream,
                )
                pipe.transformer.enable_group_offload(
                    offload_type="block_level", num_blocks_per_group=1, **offload_kw
                )
                apply_group_offloading(
                    pipe.text_encoder.model if hasattr(pipe.text_encoder, "model") else pipe.text_encoder,
                    offload_type="leaf_level",
                    **offload_kw,
                )
                if vram_gb >= 20.0:
                    pipe.vae.to("cuda")
                    pipe.audio_vae.to("cuda")
                else:
                    apply_group_offloading(
                        pipe.vae,
                        offload_type="leaf_level",
                        onload_device=torch.device("cuda"),
                        offload_device=torch.device("cpu"),
                    )
                    pipe.audio_vae.to("cuda")
                self.pipe = pipe
                _say(f"MiniMax-H3 去审查版已就绪（模式：{quant_mode_label}）", 100)

        elif kind == "llm_chat":
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

            vram_gb = vram_mb / 1024.0
            is_flagship = spec.get("llm_tier") == "flagship"

            # Smart VRAM-adaptive quantization matching T4 / L4 / A100-40GB / A100-80GB
            quant_cfg = None
            precision_label = "BF16 整卡全速"
            if is_flagship:
                if vram_gb >= 68.0:
                    quant_cfg = None
                    precision_label = "BF16 满血整卡"
                elif vram_gb >= 35.0:
                    quant_cfg = BitsAndBytesConfig(load_in_8bit=True)
                    precision_label = "8-bit 整卡量化"
                elif vram_gb >= 20.0:
                    quant_cfg = BitsAndBytesConfig(
                        load_in_4bit=True,
                        bnb_4bit_quant_type="nf4",
                        bnb_4bit_compute_dtype=torch.bfloat16,
                        bnb_4bit_use_double_quant=True,
                    )
                    precision_label = "4-bit NF4 压缩"
                else:
                    raise RuntimeError(
                        f"当前显卡仅 {vram_gb:.1f} GB（如 T4 16GB），旗舰 27B 模型最低需 L4 (24GB) 或 A100；请切换为标准档 Qwen3-8B。"
                    )
            else:
                # Standard 8B tier: BF16 on >=28GB (A100), 8-bit on L4 24GB, 4-bit NF4 on T4 16GB
                if vram_gb >= 28.0:
                    quant_cfg = None
                    precision_label = "BF16 整卡全速"
                elif vram_gb >= 20.0:
                    quant_cfg = BitsAndBytesConfig(load_in_8bit=True)
                    precision_label = "8-bit 高速量化"
                else:
                    quant_cfg = BitsAndBytesConfig(
                        load_in_4bit=True,
                        bnb_4bit_quant_type="nf4",
                        bnb_4bit_compute_dtype=torch.float16,
                        bnb_4bit_use_double_quant=True,
                    )
                    precision_label = "4-bit NF4 轻量加速"

            _say(f"正在加载分词器与 {model_id}（{precision_label}）...", 55)
            tokenizer = AutoTokenizer.from_pretrained(str(base_load_dir), local_files_only=True)
            if tokenizer.pad_token_id is None and tokenizer.eos_token_id is not None:
                tokenizer.pad_token_id = tokenizer.eos_token_id

            load_kwargs: dict[str, Any] = {
                "local_files_only": True,
                "device_map": "auto",
                "low_cpu_mem_usage": True,
            }
            if quant_cfg is not None:
                load_kwargs["quantization_config"] = quant_cfg
                load_kwargs["torch_dtype"] = torch.bfloat16 if vram_gb >= 20.0 else torch.float16
            else:
                load_kwargs["torch_dtype"] = torch.bfloat16

            try:
                llm_model = AutoModelForCausalLM.from_pretrained(str(base_load_dir), **load_kwargs)
            except Exception as exc:
                # Support multimodal-backbone models like Qwen3_5ForConditionalGeneration seamlessly
                try:
                    from transformers import AutoModelForImageTextToText

                    llm_model = AutoModelForImageTextToText.from_pretrained(str(base_load_dir), **load_kwargs)
                except Exception:
                    from transformers import AutoModel

                    llm_model = AutoModel.from_pretrained(str(base_load_dir), **load_kwargs)
                    if not hasattr(llm_model, "generate"):
                        raise exc

            llm_model.eval()
            self.pipe = llm_model
            self.llm_tokenizer = tokenizer
            self.llm_precision_mode = precision_label
            _say(f"{model_id} 已就绪（{precision_label}）", 100)
        else:
            raise RuntimeError(f"暂未实现的管道类型：{kind}")

        self._check_abort_current_load()
        self.loaded_model_id = model_id
        self.loaded_pipeline_kind = kind
        self.status = "online"
        self.status_message = f"已加载 {model_id}，等待创作任务"

    def download_model(self, model_id: str, update_cb) -> None:
        from huggingface_hub import snapshot_download

        if model_id not in KNOWN_MODELS:
            raise RuntimeError(f"未知模型：{model_id}")
        spec = KNOWN_MODELS[model_id]
        dest = WEIGHTS_ROOT / spec["local_dir_name"]
        dest.mkdir(parents=True, exist_ok=True)
        update_cb("running", 10, f"开始从 Hugging Face 拉取 {spec['repo_id']} 到 Google 云盘...")

        snapshot_download(repo_id=spec["repo_id"], local_dir=str(dest), max_workers=8)
        marker_file = MARKERS_ROOT / f"{spec['repo_id'].replace('/', '__')}__bf16.complete.json"
        marker_file.write_text(
            json.dumps(
                {
                    "repo_id": spec["repo_id"],
                    "local_dir": str(dest),
                    "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                    "bytes_on_disk": dir_size_bytes(dest),
                    "status": "complete",
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        if spec.get("extra_repo_id") and spec.get("extra_dir_name"):
            extra_dest = WEIGHTS_ROOT / spec["extra_dir_name"]
            extra_dest.mkdir(parents=True, exist_ok=True)
            update_cb("running", 75, f"正在拉取附加组件 {spec['extra_repo_id']}...")
            kwargs: dict[str, Any] = {"repo_id": spec["extra_repo_id"], "local_dir": str(extra_dest), "max_workers": 8}
            if spec.get("extra_allow_patterns"):
                kwargs["allow_patterns"] = spec["extra_allow_patterns"]
            snapshot_download(**kwargs)

        update_cb("completed", 100, f"{model_id} 已完整下载到 Google 云盘！")

    def _load_t5_tokenizer_safe(self, tok_dir: Path) -> Any:
        """Load T5 SentencePiece tokenizer reliably under transformers v5 (avoids tiktoken spiece.model crash)."""
        missing_pkgs: list[str] = []
        try:
            import sentencepiece  # noqa: F401
        except Exception:
            missing_pkgs.append("sentencepiece")
        try:
            import google.protobuf  # noqa: F401
        except Exception:
            missing_pkgs.append("protobuf")
        if missing_pkgs:
            uv_bin = shutil.which("uv")
            cmd = (
                [uv_bin, "pip", "install", "--system", "--quiet", *missing_pkgs]
                if uv_bin
                else [sys.executable, "-m", "pip", "install", "-q", *missing_pkgs]
            )
            subprocess.check_call(cmd)

        from transformers import T5Tokenizer

        try:
            return T5Tokenizer.from_pretrained(str(tok_dir), local_files_only=True)
        except Exception as first_exc:
            print(f"[PrismWorker] T5Tokenizer 默认加载遇到 transformers v5 兼容异常，切换安全构建模式：{first_exc}")
            import sentencepiece as spm

            sp_file = tok_dir / "spiece.model"
            sp = spm.SentencePieceProcessor(model_file=str(sp_file))
            vocab = [(sp.id_to_piece(i), float(sp.get_score(i))) for i in range(sp.get_piece_size())]
            return T5Tokenizer(vocab=vocab, extra_ids=100, model_max_length=128)

    def _load_input_images(self, job: dict[str, Any]) -> list[Image.Image]:
        images: list[Image.Image] = []
        for item in job.get("input_assets") or []:
            dp = item.get("drive_path")
            if dp and Path(dp).exists():
                images.append(Image.open(dp).convert("RGB"))
                continue
            dl_url = item.get("download_url")
            if dl_url:
                resp = self.session.get(f"{self.base_url}{dl_url}", timeout=60)
                resp.raise_for_status()
                images.append(Image.open(io.BytesIO(resp.content)).convert("RGB"))
        return images

    def _report_job_progress(self, job_id: str, status: str, progress: int, stage_text: str) -> None:
        self._check_cancelled(job_id)
        try:
            resp = self.session.post(
                f"{self.base_url}/api/worker/jobs/{job_id}/progress",
                json={"status": status, "progress": int(progress), "stage_text": stage_text},
                timeout=15,
            )
            if resp.status_code == 200:
                data = resp.json()
                if data.get("cancelled"):
                    self._cancelled_jobs.add(job_id)
        except Exception:
            pass
        self._check_cancelled(job_id)

    def handle_command(self, cmd: dict[str, Any]) -> None:
        cid = cmd["command_id"]
        action = cmd["action"]
        payload = cmd.get("payload") or {}

        def _upd(status: str, progress: int, message: str):
            try:
                self.session.post(
                    f"{self.base_url}/api/worker/commands/{cid}/update",
                    json={"status": status, "progress": progress, "message": message},
                    timeout=15,
                )
            except Exception:
                pass

        try:
            if action == "unload_model":
                self.unload_model()
                _upd("completed", 100, "已卸载模型并释放 GPU 显存")
            elif action == "refresh_inventory":
                installed = scan_installed_models()
                _upd("completed", 100, f"扫描完成：云盘就绪 {len(installed)} 套模型 ({', '.join(installed)})")
            elif action == "load_model":
                mid = payload["model_id"]
                self.load_model(mid, progress_cb=lambda p, m: _upd("running", p, m))
                _upd("completed", 100, f"模型 {mid} 已加载到显存，随时可出图/出片")
            elif action == "download_model":
                mid = payload["model_id"]
                self.status = "loading"
                self.status_message = f"正在下载模型 {mid} 到 Google 云盘"
                self.download_model(mid, _upd)
                self.status = "online"
                self.status_message = "下载完成，就绪"
        except _LoadingAborted:
            self.status = "online"
            self.status_message = "已按用户操作中止加载，等待新指令"
            self._abort_loading_flag = False
            _upd("failed", 0, "已按用户操作中止加载")
            print(f"[PrismWorker] 指令 {cid} ({action}) 已被用户中止")
        except Exception as exc:
            self.status = "online"
            self.status_message = f"指令失败：{exc}"
            _upd("failed", 0, f"执行失败：{exc}")
            traceback.print_exc()

    def handle_job(self, job: dict[str, Any]) -> None:
        import torch

        job_id = job["job_id"]
        task_type = job["task_type"]
        model_id = job["model_id"]
        params = job.get("params") or {}

        self.status = "busy"
        self.current_job_id = job_id
        self.status_message = f"正在推理 {task_type} ({model_id})"

        try:
            # 1. Ensure requested model is loaded (automatic frontend model switching!)
            if self.loaded_model_id != model_id:
                self._report_job_progress(job_id, "loading_model", 10, f"正在按前端要求切换加载模型 {model_id}...")
                self.load_model(
                    model_id,
                    progress_cb=lambda p, m: self._report_job_progress(
                        job_id, "loading_model", min(35, max(10, int(p * 0.35))), m
                    ),
                )
                # load_model sets self.status = 'online'; restore 'busy' while inference runs
                self.status = "busy"
                self.status_message = f"正在推理 {task_type} ({model_id})"

            self._check_cancelled(job_id)

            # 2. Execute LLM Chat, Image, or Video Pipeline
            if task_type == "chat":
                from transformers import StoppingCriteria, StoppingCriteriaList, TextIteratorStreamer

                messages_in = list(params.get("messages") or [])
                system_prompt = str(params.get("system_prompt") or "").strip()
                chat_msgs: list[dict[str, str]] = []
                if system_prompt:
                    chat_msgs.append({"role": "system", "content": system_prompt})
                for m in messages_in[-20:]:
                    role = str(m.get("role") or "user")
                    content = str(m.get("content") or "").strip()
                    if role in ("user", "assistant") and content:
                        chat_msgs.append({"role": role, "content": content})
                if not chat_msgs or chat_msgs[-1]["role"] != "user":
                    chat_msgs.append({"role": "user", "content": job["prompt"]})

                max_new_tokens = max(64, min(4096, int(params.get("max_new_tokens") or 1024)))
                temperature = max(0.05, min(1.5, float(params.get("temperature") or 0.7)))
                top_p = max(0.1, min(1.0, float(params.get("top_p") or 0.9)))
                enable_thinking = bool(params.get("enable_thinking", False))

                tok = self.llm_tokenizer
                try:
                    prompt_text = tok.apply_chat_template(
                        chat_msgs,
                        tokenize=False,
                        add_generation_prompt=True,
                        enable_thinking=enable_thinking,
                    )
                except TypeError:
                    prompt_text = tok.apply_chat_template(
                        chat_msgs,
                        tokenize=False,
                        add_generation_prompt=True,
                    )

                model_inputs = tok(prompt_text, return_tensors="pt")
                target_dev = getattr(self.pipe, "device", None)
                if target_dev is None or str(target_dev) == "meta":
                    target_dev = torch.device("cuda" if torch.cuda.is_available() else "cpu")
                model_inputs = {k: v.to(target_dev) for k, v in model_inputs.items()}

                worker_ref = self

                class _CancelStoppingCriteria(StoppingCriteria):
                    def __call__(self, input_ids, scores, **kwargs) -> bool:
                        return worker_ref._is_cancelled(job_id)

                streamer = TextIteratorStreamer(tok, skip_prompt=True, skip_special_tokens=True)
                gen_kwargs = {
                    **model_inputs,
                    "max_new_tokens": max_new_tokens,
                    "do_sample": temperature > 0.08,
                    "temperature": temperature,
                    "top_p": top_p,
                    "pad_token_id": tok.pad_token_id or tok.eos_token_id,
                    "streamer": streamer,
                    "stopping_criteria": StoppingCriteriaList([_CancelStoppingCriteria()]),
                }

                self._report_job_progress(job_id, "running", 40, "大模型正在思考并流式生成回复...")
                t0 = time.time()
                gen_err: list[Exception] = []

                def _run_gen() -> None:
                    try:
                        with torch.inference_mode():
                            self.pipe.generate(**gen_kwargs)
                    except Exception as e:
                        gen_err.append(e)

                t_gen = threading.Thread(target=_run_gen, daemon=True)
                t_gen.start()

                chunks: list[str] = []
                last_push = 0.0
                for piece in streamer:
                    self._check_cancelled(job_id)
                    chunks.append(piece)
                    now = time.time()
                    if now - last_push >= 1.0:
                        partial = "".join(chunks)
                        pct = min(94, 42 + int((len(partial) / max(1, max_new_tokens * 2.2)) * 50))
                        preview = partial[-180:].replace("\n", " ")
                        self._report_job_progress(job_id, "running", pct, f"生成中：{preview}")
                        last_push = now
                t_gen.join()
                self._check_cancelled(job_id)
                if gen_err:
                    raise gen_err[0]

                full_raw = "".join(chunks).strip()
                elapsed = max(0.1, time.time() - t0)
                thinking_text = ""
                response_text = full_raw
                if "</think>" in full_raw:
                    parts = full_raw.split("</think>", 1)
                    thinking_text = parts[0].replace("<think>", "").strip()
                    response_text = parts[1].strip()

                out_tok_count = len(tok.encode(full_raw, add_special_tokens=False)) if full_raw else 0
                hw_now = probe_gpu_stats()
                resp = self.session.post(
                    f"{self.base_url}/api/worker/jobs/{job_id}/text-result",
                    json={
                        "response_text": response_text or "(空回复)",
                        "thinking_text": thinking_text,
                        "tokens_generated": out_tok_count,
                        "tokens_per_sec": round(out_tok_count / elapsed, 1),
                        "precision_mode": self.llm_precision_mode,
                        "gpu_name": hw_now.get("gpu_name") or "",
                    },
                    timeout=30,
                )
                resp.raise_for_status()

            elif task_type in ("t2i", "i2i"):
                import math

                raw_w = int(params.get("width") or 1024)
                raw_h = int(params.get("height") or 1024)
                width = max(256, int(round(raw_w / 16.0)) * 16)
                height = max(256, int(round(raw_h / 16.0)) * 16)
                steps = int(params.get("steps") or 36)
                cfg_scale = float(params.get("cfg_scale") or 4.0)
                seed = int(params.get("seed") or 42)
                if seed < 0:
                    seed = int.from_bytes(os.urandom(3), "big") % 2_147_483_647
                gen_device = "cuda" if torch.cuda.is_available() else "cpu"
                generator = torch.Generator(device=gen_device).manual_seed(seed)

                month_dir = active_outputs_root() / dt.datetime.now().strftime("%Y-%m")
                month_dir.mkdir(parents=True, exist_ok=True)
                input_imgs = self._load_input_images(job) if task_type == "i2i" else []

                active_pipe = self.pipe
                effective_steps = steps
                strength_used: float | None = None
                if self.loaded_pipeline_kind == "flux_schnell" and task_type == "i2i" and input_imgs:
                    from diffusers import FluxImg2ImgPipeline

                    if self.aux_pipe is None:
                        if hasattr(FluxImg2ImgPipeline, "from_pipe"):
                            # Zero extra VRAM: share already-loaded transformer, text encoders & VAE
                            self.aux_pipe = FluxImg2ImgPipeline.from_pipe(self.pipe)
                        else:
                            spec = KNOWN_MODELS[model_id]
                            load_dir = self._ensure_weight_dir(
                                spec["local_dir_name"],
                                spec["repo_id"],
                                allow_patterns=spec.get("allow_patterns"),
                                est_gb=float(spec.get("est_headless_gb") or 31.4),
                            )
                            self.aux_pipe = _from_pretrained_bf16(FluxImg2ImgPipeline, str(load_dir))
                            _apply_vram_placement(
                                self.aux_pipe, probe_gpu_stats()["vram_total_mb"], prefer_full_gpu_gb=36.0
                            )
                    active_pipe = self.aux_pipe
                    strength_used = max(0.15, min(0.95, float(params.get("strength") or 0.65)))
                    # Guarantee at least 4 actual denoising steps even at low refinement strength
                    effective_steps = max(steps, int(math.ceil(4.0 / max(0.25, strength_used))))

                round_tag = f" · 第 {params.get('refine_round')} 轮精修" if params.get("refine_round") else ""
                self._report_job_progress(
                    job_id,
                    "running",
                    38,
                    f"开始 GPU 推理（{width}×{height}，{effective_steps} 步{round_tag}）",
                )

                def _step_callback(_pipe, step_idx, _timestep, cb_kwargs):
                    pct = 38 + int(((step_idx + 1) / max(1, effective_steps)) * 52)
                    self._report_job_progress(
                        job_id, "running", min(92, pct), f"GPU 正在采样推理：第 {step_idx + 1} / {effective_steps} 步"
                    )
                    return cb_kwargs

                call_kwargs: dict[str, Any] = {
                    "prompt": job["prompt"],
                    "negative_prompt": job.get("negative_prompt") or None,
                    "width": width,
                    "height": height,
                    "num_inference_steps": effective_steps,
                    "true_cfg_scale": cfg_scale,
                    "guidance_scale": cfg_scale,
                    "generator": generator,
                    "callback_on_step_end": _step_callback,
                }
                if task_type == "i2i" and input_imgs:
                    if strength_used is not None:
                        call_kwargs["image"] = input_imgs[0].resize((width, height), Image.Resampling.LANCZOS)
                        call_kwargs["strength"] = strength_used
                    else:
                        call_kwargs["image"] = input_imgs[0] if len(input_imgs) == 1 else input_imgs
                # Drop None values and filter strictly to supported args of installed diffusers pipeline
                call_kwargs = {k: v for k, v in call_kwargs.items() if v is not None}
                call_kwargs = _filter_supported_kwargs(active_pipe.__call__, call_kwargs)

                result = active_pipe(**call_kwargs)
                out_img: Image.Image = result.images[0]

                self._report_job_progress(job_id, "uploading", 95, "推理完成，正在写入 Google 云盘并回传前端...")
                drive_file = month_dir / f"{task_type}_{job_id}.png"
                out_img.save(drive_file, format="PNG")

                buf = io.BytesIO()
                out_img.save(buf, format="PNG")
                buf.seek(0)
                resp = self.session.post(
                    f"{self.base_url}/api/worker/jobs/{job_id}/artifact",
                    files={"file": (drive_file.name, buf.getvalue(), "image/png")},
                    data={
                        "media_type": "image",
                        "drive_path": str(drive_file),
                        "width": str(out_img.width),
                        "height": str(out_img.height),
                    },
                    timeout=180,
                )
                resp.raise_for_status()

            elif self.loaded_pipeline_kind == "minimax_h3":
                # MiniMax-H3 synchronized audio + video (24 fps, 5–15s, multiples of 32)
                from diffusers.utils.export_utils import encode_video, export_to_video

                raw_w = int(params.get("width") or 960)
                raw_h = int(params.get("height") or 544)
                width = max(256, int(round(raw_w / 32.0)) * 32)
                height = max(256, int(round(raw_h / 32.0)) * 32)
                steps = max(10, min(50, int(params.get("steps") or 25)))
                seed = int(params.get("seed") or 42)
                # Snap num_frames into valid [124, 362] aligned to 17 * n + 5 (5.2s – 15.1s @ 24fps)
                req_frames = int(params.get("num_frames") or 124)
                clamped_f = max(124, min(362, req_frames))
                n_idx = max(7, min(21, int(round((clamped_f - 5) / 17.0))))
                num_frames = 17 * n_idx + 5
                fps = 24

                generator = torch.Generator(device="cpu").manual_seed(seed)
                self._report_job_progress(
                    job_id,
                    "running",
                    38,
                    f"开始 MiniMax-H3 音画同步推理（{width}×{height}，{num_frames} 帧 ≈{num_frames / 24.0:.1f}s，{steps} 步）",
                )

                month_dir = active_outputs_root() / dt.datetime.now().strftime("%Y-%m")
                month_dir.mkdir(parents=True, exist_ok=True)

                call_kwargs: dict[str, Any] = {
                    "prompt": job["prompt"],
                    "width": width,
                    "height": height,
                    "num_frames": num_frames,
                    "num_inference_steps": steps,
                    "generator": generator,
                    "output": ["videos", "audio", "sampling_rate"],
                }
                if task_type == "i2v":
                    input_imgs = self._load_input_images(job)
                    if not input_imgs:
                        raise RuntimeError("图生视频缺少首帧参考图")
                    call_kwargs["image"] = input_imgs[0]
                    if len(input_imgs) >= 2:
                        call_kwargs["last_image"] = input_imgs[1]

                # Hook video scheduler.step to stream live denoising progress & honor instant cancellation
                orig_step = self.pipe.scheduler.step
                step_counter = [0]
                total_eval_steps = max(1, steps - 1)

                def _hooked_step(*s_args, **s_kwargs):
                    self._check_cancelled(job_id)
                    out = orig_step(*s_args, **s_kwargs)
                    step_counter[0] += 1
                    pct = 38 + int((step_counter[0] / total_eval_steps) * 52)
                    self._report_job_progress(
                        job_id,
                        "running",
                        min(91, pct),
                        f"MiniMax-H3 音画同步去噪：第 {step_counter[0]} / {total_eval_steps} 步",
                    )
                    return out

                self.pipe.scheduler.step = _hooked_step
                try:
                    results = self.pipe(**call_kwargs)
                finally:
                    self.pipe.scheduler.step = orig_step

                self._check_cancelled(job_id)
                self._report_job_progress(job_id, "uploading", 94, "音画渲染完成，正在合成 32kHz 立体声 MP4 并回传...")

                video_frames = results["videos"][0]
                audio_wave = results["audio"][0] if results.get("audio") is not None else None
                sample_rate = int(results.get("sampling_rate") or 32000)

                drive_file = month_dir / f"{task_type}_{job_id}.mp4"
                if audio_wave is not None:
                    encode_video(
                        video_frames,
                        fps=fps,
                        output_path=str(drive_file),
                        audio=audio_wave,
                        audio_sample_rate=sample_rate,
                    )
                else:
                    export_to_video(video_frames, str(drive_file), fps=fps)

                with drive_file.open("rb") as vf:
                    resp = self.session.post(
                        f"{self.base_url}/api/worker/jobs/{job_id}/artifact",
                        files={"file": (drive_file.name, vf, "video/mp4")},
                        data={
                            "media_type": "video",
                            "drive_path": str(drive_file),
                            "width": str(width),
                            "height": str(height),
                            "duration_sec": str(round(num_frames / float(fps), 2)),
                        },
                        timeout=300,
                    )
                    resp.raise_for_status()

            else:
                # Video T2V / I2V (Wan2.1 / LTX-Video)
                from diffusers.utils import export_to_video

                width = int(params.get("width") or 832)
                height = int(params.get("height") or 480)
                steps = int(params.get("steps") or 30)
                cfg_scale = float(params.get("cfg_scale") or 4.0)
                seed = int(params.get("seed") or 42)
                gen_device = "cuda" if torch.cuda.is_available() else "cpu"
                generator = torch.Generator(device=gen_device).manual_seed(seed)
                self._report_job_progress(job_id, "running", 38, f"开始 GPU 视频推理（{width}×{height}，{steps} 步）")

                def _step_callback(_pipe, step_idx, _timestep, cb_kwargs):
                    pct = 38 + int(((step_idx + 1) / max(1, steps)) * 52)
                    self._report_job_progress(
                        job_id, "running", min(92, pct), f"GPU 正在采样视频：第 {step_idx + 1} / {steps} 步"
                    )
                    return cb_kwargs

                month_dir = active_outputs_root() / dt.datetime.now().strftime("%Y-%m")
                month_dir.mkdir(parents=True, exist_ok=True)

                num_frames = int(params.get("num_frames") or 49)
                fps = int(params.get("fps") or 16)
                active_pipe = self.pipe

                if self.loaded_pipeline_kind == "ltx_video" and task_type == "i2v":
                    from diffusers import LTXImageToVideoPipeline

                    if self.aux_pipe is None:
                        if hasattr(LTXImageToVideoPipeline, "from_pipe"):
                            # Zero extra VRAM: share already-loaded transformer, text_encoder, vae & tokenizer!
                            self.aux_pipe = LTXImageToVideoPipeline.from_pipe(self.pipe)
                        else:
                            spec = KNOWN_MODELS[model_id]
                            load_dir = self._ensure_weight_dir(
                                spec["local_dir_name"],
                                spec["repo_id"],
                                allow_patterns=spec.get("allow_patterns"),
                                est_gb=float(spec.get("est_headless_gb") or 26.5),
                            )
                            ltx_tok = self._load_t5_tokenizer_safe(load_dir / "tokenizer")
                            self.aux_pipe = _from_pretrained_bf16(
                                LTXImageToVideoPipeline, str(load_dir), tokenizer=ltx_tok
                            )
                            _apply_vram_placement(
                                self.aux_pipe, probe_gpu_stats()["vram_total_mb"], prefer_full_gpu_gb=36.0
                            )
                    active_pipe = self.aux_pipe

                call_kwargs = {
                    "prompt": job["prompt"],
                    "negative_prompt": job.get("negative_prompt") or None,
                    "width": width,
                    "height": height,
                    "num_frames": num_frames,
                    "num_inference_steps": steps,
                    "guidance_scale": cfg_scale,
                    "generator": generator,
                    "callback_on_step_end": _step_callback,
                }
                if task_type == "i2v":
                    input_imgs = self._load_input_images(job)
                    if not input_imgs:
                        raise RuntimeError("图生视频缺少首帧参考图")
                    call_kwargs["image"] = input_imgs[0].resize((width, height))

                call_kwargs = {k: v for k, v in call_kwargs.items() if v is not None}
                call_kwargs = _filter_supported_kwargs(active_pipe.__call__, call_kwargs)

                frames = active_pipe(**call_kwargs).frames[0]
                self._report_job_progress(job_id, "uploading", 94, "视频渲染完成，正在编码 MP4 并写入 Google 云盘...")

                drive_file = month_dir / f"{task_type}_{job_id}.mp4"
                export_to_video(frames, str(drive_file), fps=fps)

                with drive_file.open("rb") as vf:
                    resp = self.session.post(
                        f"{self.base_url}/api/worker/jobs/{job_id}/artifact",
                        files={"file": (drive_file.name, vf, "video/mp4")},
                        data={
                            "media_type": "video",
                            "drive_path": str(drive_file),
                            "width": str(width),
                            "height": str(height),
                            "duration_sec": str(round(num_frames / max(1, fps), 2)),
                        },
                        timeout=300,
                    )
                    resp.raise_for_status()

            print(f"[PrismWorker] 任务完成：{job_id}")
        except _JobCancelled:
            print(f"[PrismWorker] 任务已被用户取消，立即中止并释放显卡队列：{job_id}")
            self._cancelled_jobs.discard(job_id)
        except Exception as exc:
            err_text = f"{type(exc).__name__}: {exc}"
            print(f"[PrismWorker] 任务失败：{job_id} -> {err_text}")
            traceback.print_exc()
            try:
                self.session.post(
                    f"{self.base_url}/api/worker/jobs/{job_id}/fail",
                    json={"error_message": err_text},
                    timeout=15,
                )
            except Exception:
                pass
        finally:
            self.status = "online"
            self.current_job_id = None
            self.status_message = f"就绪（当前显存模型：{self.loaded_model_id or '无'}）"

    def _bg_heartbeat_loop(self) -> None:
        """Keep worker online, report live VRAM/status, and detect user cancellations/load aborts promptly."""
        while True:
            time.sleep(2.5)
            if self.status in ("loading", "busy"):
                try:
                    resp = self.session.post(f"{self.base_url}/api/worker/register", json=self._payload(), timeout=12)
                    if resp.status_code == 200:
                        rdata = resp.json()
                        if self.current_job_id and rdata.get("cancel_current_job"):
                            self._cancelled_jobs.add(self.current_job_id)
                        if not self.current_job_id and self.status == "loading" and rdata.get("abort_loading"):
                            self._abort_loading_flag = True
                except Exception:
                    pass

    def run_forever(self, *, already_registered: bool = False) -> None:
        setup_drive_env()
        if not already_registered:
            self.register()
            threading.Thread(target=self._bg_heartbeat_loop, daemon=True).start()
        print("[PrismWorker] 开始轮询 Prism Studio 调度中台（后台 5s 保活已开启）...")
        while True:
            try:
                resp = self.session.post(
                    f"{self.base_url}/api/worker/heartbeat",
                    json=self._payload(),
                    timeout=20,
                )
                resp.raise_for_status()
                data = resp.json()
                cmd = data.get("command")
                job = data.get("job")
                if cmd:
                    print(f"[PrismWorker] 收到前端控制指令：{cmd['action']} ({cmd['command_id']})")
                    self.handle_command(cmd)
                elif job:
                    print(f"[PrismWorker] 认领到新创作任务：{job['job_id']} ({job['task_type']} / {job['model_id']})")
                    self.handle_job(job)
                else:
                    time.sleep(self.poll_interval)
            except KeyboardInterrupt:
                print("\n[PrismWorker] 收到停止信号，正在退出...")
                break
            except Exception as exc:
                print(f"[PrismWorker] 心跳通信重试中：{exc}")
                time.sleep(max(4.0, self.poll_interval))


def start_colab_worker(
    control_plane_url: str,
    worker_token: str,
    worker_name: str = "Colab-A100-主节点",
    preload_model: str | None = None,
    quantize_8bit: bool = True,
) -> None:
    """Convenience entrypoint called directly from PrismStudio_Colab_Worker.ipynb."""
    worker = PrismColabWorker(
        control_plane_url=control_plane_url,
        worker_token=worker_token,
        worker_name=worker_name,
        quantize_8bit=quantize_8bit,
    )
    setup_drive_env()
    # Register & start background heartbeat BEFORE preloading so UI immediately shows real GPU online
    # and large model preloads (30-134 GB) never trip the 270s boot-registration timeout!
    if preload_model:
        worker.status = "loading"
        worker.status_message = f"正在预加载模型：{preload_model}..."
    worker.register()
    threading.Thread(target=worker._bg_heartbeat_loop, daemon=True).start()
    if preload_model:
        print(f"[PrismWorker] 正在预加载初始模型：{preload_model}")
        try:
            worker.load_model(preload_model)
        except _LoadingAborted:
            print(f"[PrismWorker] 初始预加载 {preload_model} 已被用户中止，立即进入指令调度循环")
            worker.status = "online"
            worker.status_message = "已中止初始预加载，等待指令"
            worker._abort_loading_flag = False
        except Exception as exc:
            worker.status = "online"
            worker.status_message = f"预加载失败（可重试）：{exc}"
            traceback.print_exc()
    worker.run_forever(already_registered=True)
