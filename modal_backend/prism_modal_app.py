# -*- coding: utf-8 -*-
"""Prism Studio — Modal Serverless GPU Inference App (Auto Scale-to-Zero).

Deploy with:
    modal deploy modal_backend/prism_modal_app.py

Design:
- Models are persisted once into Modal Volume `prism-studio-models` (/models).
- Model downloads run on a cheap CPU-only container with `hf_transfer` (~$0.005 per 40GB, ZERO GPU billed).
- Inference runs on frontend-selectable scale-to-zero GPU classes (L4 / L40S / A100-40GB / A100-80GB).
- Containers stay warm for 90s between consecutive requests, then automatically scale to 0 ($0 idle cost).
"""
from __future__ import annotations

import datetime as dt
import gc
import inspect
import io
import json
import os
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

import modal

APP_NAME = "prism-studio-gpu"
VOLUME_NAME = "prism-studio-models"
MOUNT_PATH = "/models"

app = modal.App(APP_NAME)
models_volume = modal.Volume.from_name(VOLUME_NAME, create_if_missing=True)

# Ordered pip phases per compute-env-contract: pins first, then inference libs, then diffusers head
gpu_image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("git", "ffmpeg", "libgl1", "libglib2.0-0")
    .pip_install("torch>=2.5.0", "torchvision", "torchaudio")
    .pip_install(
        "huggingface_hub[hf_transfer]>=1.0",
        "transformers>=5.17",
        "accelerate>=1.1.0",
        "safetensors>=0.8.0",
        "pillow>=10.4.0",
        "imageio[ffmpeg]>=2.35.0",
        "ftfy",
        "sentencepiece",
        "protobuf",
    )
    .pip_install("git+https://github.com/huggingface/diffusers.git")
    .env(
        {
            "HF_HOME": f"{MOUNT_PATH}/hf_home",
            "HF_HUB_CACHE": f"{MOUNT_PATH}/hf_home/hub",
            "HF_HUB_ENABLE_HF_TRANSFER": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
            "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True",
        }
    )
)

cpu_image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("huggingface_hub[hf_transfer]>=1.0")
    .env(
        {
            "HF_HOME": f"{MOUNT_PATH}/hf_home",
            "HF_HUB_CACHE": f"{MOUNT_PATH}/hf_home/hub",
            "HF_HUB_ENABLE_HF_TRANSFER": "1",
            "HF_HUB_DISABLE_TELEMETRY": "1",
        }
    )
)

# Model registry synchronized with backend/catalog.py
MODEL_SPECS: dict[str, dict[str, Any]] = {
    "qwen-image-2.1-uncensored": {
        "pipeline_kind": "qwen_image_21_uncensored",
        "repo_id": "Qwen/Qwen-Image-2.1",
        "extra_repo_id": "hletrd/Qwen-Image-2.1-Uncensored",
        "local_dir_name": "Qwen-Image-2.1",
        "extra_dir_name": "Qwen-Image-2.1-Uncensored-TE",
        "extra_allow_patterns": ["text_encoder/*"],
        "min_vram_gb": 22,
    },
    "qwen-image-2.1-official": {
        "pipeline_kind": "qwen_image_21_official",
        "repo_id": "Qwen/Qwen-Image-2.1",
        "extra_repo_id": None,
        "local_dir_name": "Qwen-Image-2.1",
        "extra_dir_name": None,
        "min_vram_gb": 22,
    },
    "flux-1-schnell": {
        "pipeline_kind": "flux_schnell",
        "repo_id": "black-forest-labs/FLUX.1-schnell",
        "extra_repo_id": None,
        "local_dir_name": "FLUX.1-schnell",
        "extra_dir_name": None,
        "min_vram_gb": 16,
    },
    "wan2.1-t2v-1.3b": {
        "pipeline_kind": "wan_t2v",
        "repo_id": "Wan-AI/Wan2.1-T2V-1.3B-Diffusers",
        "extra_repo_id": None,
        "local_dir_name": "Wan2.1-T2V-1.3B-Diffusers",
        "extra_dir_name": None,
        "min_vram_gb": 16,
    },
    "ltx-video": {
        "pipeline_kind": "ltx_video",
        "repo_id": "Lightricks/LTX-Video",
        "extra_repo_id": None,
        "local_dir_name": "LTX-Video",
        "extra_dir_name": None,
        "min_vram_gb": 16,
    },
    "wan2.1-i2v-14b-480p": {
        "pipeline_kind": "wan_i2v",
        "repo_id": "Wan-AI/Wan2.1-I2V-14B-480P-Diffusers",
        "extra_repo_id": None,
        "local_dir_name": "Wan2.1-I2V-14B-480P-Diffusers",
        "extra_dir_name": None,
        "min_vram_gb": 38,
    },
}


def _dir_size_bytes(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for root, _, files in os.walk(path):
        for fn in files:
            try:
                total += (Path(root) / fn).stat().st_size
            except OSError:
                pass
    return total


def _scan_volume_models() -> dict[str, Any]:
    weights_root = Path(MOUNT_PATH) / "weights"
    markers_root = Path(MOUNT_PATH) / "markers"
    ready: list[str] = []
    sizes_gb: dict[str, float] = {}

    for mid, spec in MODEL_SPECS.items():
        base_dir = weights_root / spec["local_dir_name"]
        base_ok = base_dir.exists() and any(base_dir.iterdir())
        extra_ok = True
        if spec.get("extra_dir_name"):
            extra_dir = weights_root / spec["extra_dir_name"]
            extra_ok = extra_dir.exists() and any(extra_dir.iterdir())
        if base_ok and extra_ok:
            ready.append(mid)
            marker = markers_root / f"{mid}.complete.json"
            if marker.exists():
                try:
                    data = json.loads(marker.read_text(encoding="utf-8"))
                    if data.get("bytes_on_disk"):
                        sizes_gb[mid] = round(data["bytes_on_disk"] / (1024**3), 2)
                except Exception:
                    pass
    return {"installed_models": ready, "sizes_gb": sizes_gb}


@app.function(
    image=cpu_image,
    cpu=2.0,
    memory=4096,
    volumes={MOUNT_PATH: models_volume},
    timeout=180,
)
def list_volume_models() -> dict[str, Any]:
    models_volume.reload()
    return _scan_volume_models()


@app.function(
    image=cpu_image,
    cpu=4.0,
    memory=16384,
    volumes={MOUNT_PATH: models_volume},
    timeout=3600,
)
def download_model_to_volume(model_id: str) -> dict[str, Any]:
    """Download open-source weights directly into Modal Volume on a cheap CPU container (zero GPU cost)."""
    from huggingface_hub import snapshot_download

    if model_id not in MODEL_SPECS:
        raise ValueError(f"Unknown model_id: {model_id}")

    t0 = time.time()
    spec = MODEL_SPECS[model_id]
    weights_root = Path(MOUNT_PATH) / "weights"
    markers_root = Path(MOUNT_PATH) / "markers"
    weights_root.mkdir(parents=True, exist_ok=True)
    markers_root.mkdir(parents=True, exist_ok=True)

    base_dest = weights_root / spec["local_dir_name"]
    base_dest.mkdir(parents=True, exist_ok=True)
    print(f"[ModalCPU] Downloading {spec['repo_id']} -> {base_dest}")
    snapshot_download(repo_id=spec["repo_id"], local_dir=str(base_dest), max_workers=8)

    total_bytes = _dir_size_bytes(base_dest)
    if spec.get("extra_repo_id") and spec.get("extra_dir_name"):
        extra_dest = weights_root / spec["extra_dir_name"]
        extra_dest.mkdir(parents=True, exist_ok=True)
        print(f"[ModalCPU] Downloading extra {spec['extra_repo_id']} -> {extra_dest}")
        kwargs: dict[str, Any] = {
            "repo_id": spec["extra_repo_id"],
            "local_dir": str(extra_dest),
            "max_workers": 8,
        }
        if spec.get("extra_allow_patterns"):
            kwargs["allow_patterns"] = spec["extra_allow_patterns"]
        snapshot_download(**kwargs)
        total_bytes += _dir_size_bytes(extra_dest)

    marker = markers_root / f"{model_id}.complete.json"
    marker.write_text(
        json.dumps(
            {
                "model_id": model_id,
                "repo_id": spec["repo_id"],
                "extra_repo_id": spec.get("extra_repo_id"),
                "bytes_on_disk": total_bytes,
                "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    models_volume.commit()
    elapsed = round(time.time() - t0, 1)
    print(f"[ModalCPU] Completed {model_id} ({total_bytes / (1024**3):.2f} GiB) in {elapsed}s")
    return {
        "ok": True,
        "model_id": model_id,
        "gb": round(total_bytes / (1024**3), 2),
        "elapsed_sec": elapsed,
        **_scan_volume_models(),
    }


@app.function(
    image=cpu_image,
    cpu=2.0,
    memory=4096,
    volumes={MOUNT_PATH: models_volume},
    timeout=300,
)
def delete_volume_model(model_id: str) -> dict[str, Any]:
    if model_id not in MODEL_SPECS:
        raise ValueError(f"Unknown model_id: {model_id}")
    spec = MODEL_SPECS[model_id]
    # Protect shared Qwen-Image-2.1 base dir if deleting only uncensored TE variant
    if model_id == "qwen-image-2.1-uncensored" and spec.get("extra_dir_name"):
        shutil.rmtree(Path(MOUNT_PATH) / "weights" / spec["extra_dir_name"], ignore_errors=True)
    else:
        shutil.rmtree(Path(MOUNT_PATH) / "weights" / spec["local_dir_name"], ignore_errors=True)
    marker = Path(MOUNT_PATH) / "markers" / f"{model_id}.complete.json"
    if marker.exists():
        marker.unlink()
    models_volume.commit()
    return {"ok": True, **_scan_volume_models()}


def _from_pretrained_bf16(cls, path: str, **extra_kwargs):
    import torch

    try:
        return cls.from_pretrained(path, torch_dtype=torch.bfloat16, local_files_only=True, **extra_kwargs)
    except TypeError:
        return cls.from_pretrained(path, dtype=torch.bfloat16, local_files_only=True, **extra_kwargs)


def _filter_supported_kwargs(callable_obj, kwargs: dict[str, Any]) -> dict[str, Any]:
    sig = inspect.signature(callable_obj)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if has_var_kw:
        return kwargs
    return {k: v for k, v in kwargs.items() if k in sig.parameters}


class _BasePrismGpuEngine:
    """Shared inference engine inherited by each Modal GPU tier class."""

    gpu_label: str = "Modal GPU"

    @modal.enter()
    def init_container(self):
        import torch

        models_volume.reload()
        self.loaded_model_id: str | None = None
        self.loaded_kind: str | None = None
        self.pipe: Any = None
        self.aux_pipe: Any = None
        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            self.gpu_name = props.name
            self.vram_gb = round(props.total_memory / (1024**3), 1)
        else:
            self.gpu_name = self.gpu_label
            self.vram_gb = 0.0
        print(f"[PrismModal] Container ready: {self.gpu_name} ({self.vram_gb} GiB VRAM)")

    def _unload(self):
        import torch

        if self.pipe is not None:
            del self.pipe
            self.pipe = None
        if self.aux_pipe is not None:
            del self.aux_pipe
            self.aux_pipe = None
        self.loaded_model_id = None
        self.loaded_kind = None
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()

    def _place_on_device(self, pipe, full_gpu_threshold_gb: float):
        if self.vram_gb >= full_gpu_threshold_gb:
            pipe.to("cuda")
            return "full_gpu"
        if hasattr(pipe, "enable_model_cpu_offload"):
            pipe.enable_model_cpu_offload()
            return "cpu_offload"
        pipe.to("cuda")
        return "cuda"

    def _ensure_model(self, model_id: str) -> str:
        if self.loaded_model_id == model_id and self.pipe is not None:
            return "already_loaded"

        models_volume.reload()
        if model_id not in MODEL_SPECS:
            raise ValueError(f"Unsupported model: {model_id}")
        spec = MODEL_SPECS[model_id]

        if self.vram_gb > 0 and self.vram_gb + 2.0 < spec["min_vram_gb"]:
            raise RuntimeError(
                f"模型 {model_id} 最低需要约 {spec['min_vram_gb']} GB 显存，"
                f"当前所选显卡为 {self.gpu_name} ({self.vram_gb} GiB)，请在前端切换更高规格显卡（如 L40S 48GB 或 A100）。"
            )

        weights_root = Path(MOUNT_PATH) / "weights"
        base_dir = weights_root / spec["local_dir_name"]
        if not (base_dir.exists() and any(base_dir.iterdir())):
            raise RuntimeError(
                f"Modal 云盘中尚未同步模型 {model_id}，请先在管理员后台 /admin 点击「CPU 极速拉取权重到 Modal 云盘」。"
            )

        self._unload()
        kind = spec["pipeline_kind"]
        mode = "unknown"

        if kind in ("qwen_image_21_uncensored", "qwen_image_21_official"):
            from diffusers import QwenImage21Pipeline

            extra_kwargs: dict[str, Any] = {}
            if kind == "qwen_image_21_uncensored":
                te_dir = weights_root / spec["extra_dir_name"] / "text_encoder"
                if not te_dir.exists():
                    raise RuntimeError(f"Modal 云盘缺少去审查文本编码器：{te_dir}")
                from transformers import Qwen3VLForConditionalGeneration

                extra_kwargs["text_encoder"] = _from_pretrained_bf16(
                    Qwen3VLForConditionalGeneration, str(te_dir)
                )

            pipe = _from_pretrained_bf16(QwenImage21Pipeline, str(base_dir), **extra_kwargs)
            # Qwen-Image-2.1 BF16 is ~30.84 GiB -> fits completely in L40S (48GB) & A100-80GB!
            mode = self._place_on_device(pipe, full_gpu_threshold_gb=44.0)
            if self.vram_gb < 36.0 and hasattr(pipe, "vae"):
                if hasattr(pipe.vae, "enable_slicing"):
                    pipe.vae.enable_slicing()
                if hasattr(pipe.vae, "enable_tiling"):
                    pipe.vae.enable_tiling()
            self.pipe = pipe

        elif kind == "flux_schnell":
            from diffusers import FluxPipeline

            pipe = _from_pretrained_bf16(FluxPipeline, str(base_dir))
            mode = self._place_on_device(pipe, full_gpu_threshold_gb=36.0)
            self.pipe = pipe

        elif kind == "wan_t2v":
            from diffusers import WanPipeline

            pipe = _from_pretrained_bf16(WanPipeline, str(base_dir))
            mode = self._place_on_device(pipe, full_gpu_threshold_gb=22.0)
            self.pipe = pipe

        elif kind == "wan_i2v":
            from diffusers import WanImageToVideoPipeline

            pipe = _from_pretrained_bf16(WanImageToVideoPipeline, str(base_dir))
            mode = self._place_on_device(pipe, full_gpu_threshold_gb=65.0)
            self.pipe = pipe

        elif kind == "ltx_video":
            from diffusers import LTXPipeline

            pipe = _from_pretrained_bf16(LTXPipeline, str(base_dir))
            mode = self._place_on_device(pipe, full_gpu_threshold_gb=30.0)
            self.pipe = pipe
        else:
            raise RuntimeError(f"Unknown pipeline kind: {kind}")

        self.loaded_model_id = model_id
        self.loaded_kind = kind
        return mode

    @modal.method()
    def warmup(self, model_id: str) -> dict[str, Any]:
        t0 = time.time()
        mode = self._ensure_model(model_id)
        return {
            "ok": True,
            "gpu_name": self.gpu_name,
            "vram_gb": self.vram_gb,
            "model_id": model_id,
            "placement_mode": mode,
            "elapsed_sec": round(time.time() - t0, 2),
        }

    @modal.method()
    def infer(
        self,
        task_type: str,
        model_id: str,
        prompt: str,
        negative_prompt: str = "",
        params: dict[str, Any] | None = None,
        input_images_bytes: list[bytes] | None = None,
    ) -> dict[str, Any]:
        import torch
        from PIL import Image

        t0 = time.time()
        params = params or {}
        placement = self._ensure_model(model_id)

        width = int(params.get("width") or 1024)
        height = int(params.get("height") or 1024)
        steps = int(params.get("steps") or 36)
        cfg_scale = float(params.get("cfg_scale") or 4.0)
        seed = int(params.get("seed") or 42)
        gen = torch.Generator(device="cuda" if torch.cuda.is_available() else "cpu").manual_seed(seed)

        pil_inputs = [Image.open(io.BytesIO(b)).convert("RGB") for b in (input_images_bytes or [])]

        if task_type in ("t2i", "i2i"):
            call_kwargs: dict[str, Any] = {
                "prompt": prompt,
                "negative_prompt": negative_prompt or None,
                "width": width,
                "height": height,
                "num_inference_steps": steps,
                "true_cfg_scale": cfg_scale,
                "guidance_scale": cfg_scale,
                "generator": gen,
            }
            if task_type == "i2i" and pil_inputs:
                call_kwargs["image"] = pil_inputs[0] if len(pil_inputs) == 1 else pil_inputs

            call_kwargs = {k: v for k, v in call_kwargs.items() if v is not None}
            call_kwargs = _filter_supported_kwargs(self.pipe.__call__, call_kwargs)

            out_img: Image.Image = self.pipe(**call_kwargs).images[0]
            buf = io.BytesIO()
            out_img.save(buf, format="PNG")
            return {
                "ok": True,
                "media_type": "image",
                "filename": f"{task_type}_{model_id}_{seed}.png",
                "data": buf.getvalue(),
                "width": out_img.width,
                "height": out_img.height,
                "duration_sec": None,
                "gpu_name": self.gpu_name,
                "placement_mode": placement,
                "elapsed_sec": round(time.time() - t0, 2),
            }

        # Video (T2V / I2V)
        from diffusers.utils import export_to_video

        num_frames = int(params.get("num_frames") or 49)
        fps = int(params.get("fps") or 16)
        active_pipe = self.pipe

        if self.loaded_kind == "ltx_video" and task_type == "i2v":
            from diffusers import LTXImageToVideoPipeline

            if self.aux_pipe is None:
                spec = MODEL_SPECS[model_id]
                base_dir = Path(MOUNT_PATH) / "weights" / spec["local_dir_name"]
                self.aux_pipe = _from_pretrained_bf16(LTXImageToVideoPipeline, str(base_dir))
                self._place_on_device(self.aux_pipe, full_gpu_threshold_gb=30.0)
            active_pipe = self.aux_pipe

        call_kwargs = {
            "prompt": prompt,
            "negative_prompt": negative_prompt or None,
            "width": width,
            "height": height,
            "num_frames": num_frames,
            "num_inference_steps": steps,
            "guidance_scale": cfg_scale,
            "generator": gen,
        }
        if task_type == "i2v":
            if not pil_inputs:
                raise ValueError("图生视频缺少首帧参考图")
            call_kwargs["image"] = pil_inputs[0].resize((width, height))

        call_kwargs = {k: v for k, v in call_kwargs.items() if v is not None}
        call_kwargs = _filter_supported_kwargs(active_pipe.__call__, call_kwargs)

        frames = active_pipe(**call_kwargs).frames[0]
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tf:
            tmp_mp4 = Path(tf.name)
        try:
            export_to_video(frames, str(tmp_mp4), fps=fps)
            video_bytes = tmp_mp4.read_bytes()
        finally:
            if tmp_mp4.exists():
                tmp_mp4.unlink()

        return {
            "ok": True,
            "media_type": "video",
            "filename": f"{task_type}_{model_id}_{seed}.mp4",
            "data": video_bytes,
            "width": width,
            "height": height,
            "duration_sec": round(num_frames / max(1, fps), 2),
            "gpu_name": self.gpu_name,
            "placement_mode": placement,
            "elapsed_sec": round(time.time() - t0, 2),
        }


@app.cls(
    image=gpu_image,
    gpu="L4",
    cpu=4.0,
    memory=49152,
    volumes={MOUNT_PATH: models_volume},
    scaledown_window=90,
    max_containers=2,
    timeout=900,
)
class PrismGpuL4(_BasePrismGpuEngine):
    gpu_label = "NVIDIA L4 (24GB)"


@app.cls(
    image=gpu_image,
    gpu="L40S",
    cpu=4.0,
    memory=65536,
    volumes={MOUNT_PATH: models_volume},
    scaledown_window=90,
    max_containers=2,
    timeout=900,
)
class PrismGpuL40S(_BasePrismGpuEngine):
    gpu_label = "NVIDIA L40S (48GB)"


@app.cls(
    image=gpu_image,
    gpu="A100-40GB",
    cpu=4.0,
    memory=65536,
    volumes={MOUNT_PATH: models_volume},
    scaledown_window=90,
    max_containers=2,
    timeout=900,
)
class PrismGpuA100_40(_BasePrismGpuEngine):
    gpu_label = "NVIDIA A100-40GB"


@app.cls(
    image=gpu_image,
    gpu="A100-80GB",
    cpu=4.0,
    memory=81920,
    volumes={MOUNT_PATH: models_volume},
    scaledown_window=90,
    max_containers=2,
    timeout=1200,
)
class PrismGpuA100_80(_BasePrismGpuEngine):
    gpu_label = "NVIDIA A100-80GB"
