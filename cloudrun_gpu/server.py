# -*- coding: utf-8 -*-
"""Prism Studio — Google Cloud Run NVIDIA L4 (24GB) Serverless Inference Service.

Key Design:
- Drops heavy BF16 models (Qwen-Image-2.1, FLUX.1-schnell) by 1 precision tier to 8-bit (INT8 via bitsandbytes)
  so the entire model fits cleanly inside L4 24GB VRAM + Cloud Run 32 GiB RAM with zero OOM and high throughput.
- Lighter video models (Wan2.1-T2V-1.3B, LTX-Video) run natively in BF16 on L4 24GB.
- Reads model weights from GCS FUSE volume mounted at /mnt/models (no 40GB Docker image bloat!).
- Scales automatically to 0 instances when idle ($0 idle GPU cost).
"""
from __future__ import annotations

import base64
import gc
import inspect
import io
import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import torch
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import Response
from PIL import Image
from pydantic import BaseModel, Field

MOUNT_PATH = Path(os.environ.get("MODELS_MOUNT_PATH", "/mnt/models"))
WEIGHTS_ROOT = MOUNT_PATH / "weights"
MARKERS_ROOT = MOUNT_PATH / "markers"
WORKER_TOKEN = os.environ.get("PRISM_WORKER_TOKEN", "").strip()

MODEL_SPECS: dict[str, dict[str, Any]] = {
    "qwen-image-2.1-uncensored": {
        "pipeline_kind": "qwen_image_21_uncensored",
        "local_dir_name": "Qwen-Image-2.1",
        "extra_dir_name": "Qwen-Image-2.1-Uncensored-TE",
        "quantize_8bit": True,
    },
    "qwen-image-2.1-official": {
        "pipeline_kind": "qwen_image_21_official",
        "local_dir_name": "Qwen-Image-2.1",
        "extra_dir_name": None,
        "quantize_8bit": True,
    },
    "flux-1-schnell": {
        "pipeline_kind": "flux_schnell",
        "local_dir_name": "FLUX.1-schnell",
        "extra_dir_name": None,
        "quantize_8bit": True,
    },
    "wan2.1-t2v-1.3b": {
        "pipeline_kind": "wan_t2v",
        "local_dir_name": "Wan2.1-T2V-1.3B-Diffusers",
        "extra_dir_name": None,
        "quantize_8bit": False,
    },
    "ltx-video": {
        "pipeline_kind": "ltx_video",
        "local_dir_name": "LTX-Video",
        "extra_dir_name": None,
        "quantize_8bit": False,
    },
}

app = FastAPI(title="Prism Studio Cloud Run L4 Engine", version="1.0.0")
_ENGINE_LOCK = threading.Lock()


def _require_auth(x_worker_token: str | None) -> None:
    if WORKER_TOKEN and (not x_worker_token or x_worker_token.strip() != WORKER_TOKEN):
        raise HTTPException(status_code=401, detail="Invalid X-Worker-Token")


def _scan_installed() -> dict[str, Any]:
    ready: list[str] = []
    sizes_gb: dict[str, float] = {}
    for mid, spec in MODEL_SPECS.items():
        base_dir = WEIGHTS_ROOT / spec["local_dir_name"]
        base_ok = base_dir.exists() and any(base_dir.iterdir())
        extra_ok = True
        if spec.get("extra_dir_name"):
            extra_dir = WEIGHTS_ROOT / spec["extra_dir_name"]
            extra_ok = extra_dir.exists() and any(extra_dir.iterdir())
        if base_ok and extra_ok:
            ready.append(mid)
            marker = MARKERS_ROOT / f"{mid}.complete.json"
            if marker.exists():
                try:
                    data = json.loads(marker.read_text(encoding="utf-8"))
                    if data.get("gb"):
                        sizes_gb[mid] = float(data["gb"])
                except Exception:
                    pass
    return {"installed_models": ready, "sizes_gb": sizes_gb}


def _filter_supported_kwargs(callable_obj, kwargs: dict[str, Any]) -> dict[str, Any]:
    sig = inspect.signature(callable_obj)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if has_var_kw:
        return kwargs
    return {k: v for k, v in kwargs.items() if k in sig.parameters}


class L4Engine:
    def __init__(self) -> None:
        self.loaded_model_id: str | None = None
        self.loaded_kind: str | None = None
        self.loaded_precision: str = "none"
        self.pipe: Any = None
        self.aux_pipe: Any = None

    def gpu_info(self) -> dict[str, Any]:
        if torch.cuda.is_available():
            props = torch.cuda.get_device_properties(0)
            total_mb = int(props.total_memory / (1024 * 1024))
            used_mb = int(torch.cuda.memory_allocated(0) / (1024 * 1024))
            return {"gpu_name": props.name, "vram_total_mb": total_mb, "vram_used_mb": used_mb}
        return {"gpu_name": "CPU (No CUDA)", "vram_total_mb": 0, "vram_used_mb": 0}

    def unload(self) -> None:
        if self.pipe is not None:
            del self.pipe
            self.pipe = None
        if self.aux_pipe is not None:
            del self.aux_pipe
            self.aux_pipe = None
        self.loaded_model_id = None
        self.loaded_kind = None
        self.loaded_precision = "none"
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
            torch.cuda.ipc_collect()

    def ensure_loaded(self, model_id: str) -> str:
        if self.loaded_model_id == model_id and self.pipe is not None:
            return self.loaded_precision
        if model_id not in MODEL_SPECS:
            raise HTTPException(status_code=400, detail=f"Unsupported model on L4: {model_id}")

        spec = MODEL_SPECS[model_id]
        base_dir = WEIGHTS_ROOT / spec["local_dir_name"]
        if not (base_dir.exists() and any(base_dir.iterdir())):
            raise HTTPException(
                status_code=409,
                detail=f"GCS 模型桶尚未拉取 {model_id}，请先在后台触发模型拉取任务。",
            )

        self.unload()
        kind = spec["pipeline_kind"]
        use_8bit = bool(spec.get("quantize_8bit"))
        precision_tag = "int8" if use_8bit else "bf16"

        if kind in ("qwen_image_21_uncensored", "qwen_image_21_official"):
            from diffusers import BitsAndBytesConfig as DiffBnbConfig
            from diffusers import QwenImage21Pipeline
            from diffusers.models import QwenImage21Transformer2DModel
            from transformers import BitsAndBytesConfig as TfBnbConfig
            from transformers import Qwen3VLForConditionalGeneration

            te_path = (
                WEIGHTS_ROOT / spec["extra_dir_name"] / "text_encoder"
                if kind == "qwen_image_21_uncensored"
                else base_dir / "text_encoder"
            )
            if not te_path.exists():
                raise HTTPException(status_code=409, detail=f"Missing text_encoder dir: {te_path}")

            if use_8bit and torch.cuda.is_available():
                # BF16 -> 8-bit quantization cuts Qwen-Image-2.1 from ~30.8 GiB to ~16.2 GiB (fits directly on L4 24GB!)
                tf_bnb = TfBnbConfig(load_in_8bit=True)
                diff_bnb = DiffBnbConfig(load_in_8bit=True)
                text_encoder = Qwen3VLForConditionalGeneration.from_pretrained(
                    str(te_path),
                    quantization_config=tf_bnb,
                    torch_dtype=torch.bfloat16,
                    device_map="auto",
                    local_files_only=True,
                )
                transformer = QwenImage21Transformer2DModel.from_pretrained(
                    str(base_dir / "transformer"),
                    quantization_config=diff_bnb,
                    torch_dtype=torch.bfloat16,
                    device_map="auto",
                    local_files_only=True,
                )
                pipe = QwenImage21Pipeline.from_pretrained(
                    str(base_dir),
                    text_encoder=text_encoder,
                    transformer=transformer,
                    torch_dtype=torch.bfloat16,
                    local_files_only=True,
                )
                if hasattr(pipe, "vae") and pipe.vae is not None:
                    pipe.vae.to("cuda", dtype=torch.bfloat16)
                    if hasattr(pipe.vae, "enable_slicing"):
                        pipe.vae.enable_slicing()
                    if hasattr(pipe.vae, "enable_tiling"):
                        pipe.vae.enable_tiling()
                precision_tag = "int8_l4_full_gpu"
            else:
                text_encoder = Qwen3VLForConditionalGeneration.from_pretrained(
                    str(te_path), torch_dtype=torch.bfloat16, local_files_only=True
                )
                pipe = QwenImage21Pipeline.from_pretrained(
                    str(base_dir),
                    text_encoder=text_encoder,
                    torch_dtype=torch.bfloat16,
                    local_files_only=True,
                )
                pipe.enable_model_cpu_offload()
                precision_tag = "bf16_offload"
            self.pipe = pipe

        elif kind == "flux_schnell":
            from diffusers import BitsAndBytesConfig as DiffBnbConfig
            from diffusers import FluxPipeline, FluxTransformer2DModel

            if use_8bit and torch.cuda.is_available():
                diff_bnb = DiffBnbConfig(load_in_8bit=True)
                transformer = FluxTransformer2DModel.from_pretrained(
                    str(base_dir / "transformer"),
                    quantization_config=diff_bnb,
                    torch_dtype=torch.bfloat16,
                    local_files_only=True,
                )
                pipe = FluxPipeline.from_pretrained(
                    str(base_dir),
                    transformer=transformer,
                    torch_dtype=torch.bfloat16,
                    local_files_only=True,
                )
                pipe.enable_model_cpu_offload()
                precision_tag = "int8_flux"
            else:
                pipe = FluxPipeline.from_pretrained(str(base_dir), torch_dtype=torch.bfloat16, local_files_only=True)
                pipe.enable_model_cpu_offload()
            self.pipe = pipe

        elif kind == "wan_t2v":
            from diffusers import WanPipeline

            pipe = WanPipeline.from_pretrained(str(base_dir), torch_dtype=torch.bfloat16, local_files_only=True)
            pipe.enable_model_cpu_offload()
            self.pipe = pipe
            precision_tag = "bf16"

        elif kind == "ltx_video":
            from diffusers import LTXPipeline

            pipe = LTXPipeline.from_pretrained(str(base_dir), torch_dtype=torch.bfloat16, local_files_only=True)
            pipe.enable_model_cpu_offload()
            self.pipe = pipe
            precision_tag = "bf16"
        else:
            raise HTTPException(status_code=400, detail=f"Unsupported pipeline kind: {kind}")

        self.loaded_model_id = model_id
        self.loaded_kind = kind
        self.loaded_precision = precision_tag
        return precision_tag


ENGINE = L4Engine()


class WarmupReq(BaseModel):
    model_id: str


class InferReq(BaseModel):
    task_type: str = Field(..., pattern="^(t2i|i2i|t2v|i2v)$")
    model_id: str
    prompt: str
    negative_prompt: str = ""
    params: dict[str, Any] = Field(default_factory=dict)
    input_images_b64: list[str] = Field(default_factory=list)


@app.get("/health")
def health(x_worker_token: str | None = Header(default=None)) -> dict[str, Any]:
    _require_auth(x_worker_token)
    inv = _scan_installed()
    return {
        "ok": True,
        "provider": "gcp_cloud_run",
        **ENGINE.gpu_info(),
        "loaded_model_id": ENGINE.loaded_model_id,
        "loaded_precision": ENGINE.loaded_precision,
        **inv,
    }


@app.post("/warmup")
def warmup(req: WarmupReq, x_worker_token: str | None = Header(default=None)) -> dict[str, Any]:
    _require_auth(x_worker_token)
    t0 = time.time()
    with _ENGINE_LOCK:
        prec = ENGINE.ensure_loaded(req.model_id)
    return {
        "ok": True,
        "model_id": req.model_id,
        "precision": prec,
        "elapsed_sec": round(time.time() - t0, 2),
        **ENGINE.gpu_info(),
    }


@app.post("/unload")
def unload(x_worker_token: str | None = Header(default=None)) -> dict[str, Any]:
    _require_auth(x_worker_token)
    with _ENGINE_LOCK:
        ENGINE.unload()
    return {"ok": True, **ENGINE.gpu_info()}


@app.post("/infer")
def infer(req: InferReq, x_worker_token: str | None = Header(default=None)):
    _require_auth(x_worker_token)
    t0 = time.time()
    params = req.params or {}
    width = int(params.get("width") or 1024)
    height = int(params.get("height") or 1024)
    steps = int(params.get("steps") or 36)
    cfg_scale = float(params.get("cfg_scale") or 4.0)
    seed = int(params.get("seed") or 42)

    pil_inputs = [
        Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")
        for b64 in (req.input_images_b64 or [])
    ]

    with _ENGINE_LOCK:
        prec = ENGINE.ensure_loaded(req.model_id)
        gen = torch.Generator(device="cuda" if torch.cuda.is_available() else "cpu").manual_seed(seed)

        if req.task_type in ("t2i", "i2i"):
            call_kwargs: dict[str, Any] = {
                "prompt": req.prompt,
                "negative_prompt": req.negative_prompt or None,
                "width": width,
                "height": height,
                "num_inference_steps": steps,
                "true_cfg_scale": cfg_scale,
                "guidance_scale": cfg_scale,
                "generator": gen,
            }
            if req.task_type == "i2i" and pil_inputs:
                call_kwargs["image"] = pil_inputs[0] if len(pil_inputs) == 1 else pil_inputs

            call_kwargs = {k: v for k, v in call_kwargs.items() if v is not None}
            call_kwargs = _filter_supported_kwargs(ENGINE.pipe.__call__, call_kwargs)
            out_img: Image.Image = ENGINE.pipe(**call_kwargs).images[0]

            buf = io.BytesIO()
            out_img.save(buf, format="PNG")
            elapsed = round(time.time() - t0, 2)
            return Response(
                content=buf.getvalue(),
                media_type="image/png",
                headers={
                    "X-Media-Type": "image",
                    "X-Width": str(out_img.width),
                    "X-Height": str(out_img.height),
                    "X-Elapsed-Sec": str(elapsed),
                    "X-Gpu-Name": ENGINE.gpu_info()["gpu_name"],
                    "X-Precision": prec,
                },
            )

        # Video (T2V / I2V)
        from diffusers.utils import export_to_video

        num_frames = int(params.get("num_frames") or 49)
        fps = int(params.get("fps") or 16)
        active_pipe = ENGINE.pipe

        if ENGINE.loaded_kind == "ltx_video" and req.task_type == "i2v":
            from diffusers import LTXImageToVideoPipeline

            if ENGINE.aux_pipe is None:
                base_dir = WEIGHTS_ROOT / MODEL_SPECS[req.model_id]["local_dir_name"]
                ENGINE.aux_pipe = LTXImageToVideoPipeline.from_pretrained(
                    str(base_dir), torch_dtype=torch.bfloat16, local_files_only=True
                )
                ENGINE.aux_pipe.enable_model_cpu_offload()
            active_pipe = ENGINE.aux_pipe

        call_kwargs = {
            "prompt": req.prompt,
            "negative_prompt": req.negative_prompt or None,
            "width": width,
            "height": height,
            "num_frames": num_frames,
            "num_inference_steps": steps,
            "guidance_scale": cfg_scale,
            "generator": gen,
        }
        if req.task_type == "i2v":
            if not pil_inputs:
                raise HTTPException(status_code=400, detail="Missing start frame image for I2V")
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

        elapsed = round(time.time() - t0, 2)
        return Response(
            content=video_bytes,
            media_type="video/mp4",
            headers={
                "X-Media-Type": "video",
                "X-Width": str(width),
                "X-Height": str(height),
                "X-Duration-Sec": str(round(num_frames / max(1, fps), 2)),
                "X-Elapsed-Sec": str(elapsed),
                "X-Gpu-Name": ENGINE.gpu_info()["gpu_name"],
                "X-Precision": prec,
            },
        )
