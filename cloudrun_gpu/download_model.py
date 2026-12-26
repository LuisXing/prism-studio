# -*- coding: utf-8 -*-
"""Cloud Run CPU Job helper: downloads open-source Hugging Face weights directly into GCS FUSE mount (/mnt/models) at zero GPU cost."""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

from huggingface_hub import snapshot_download

MOUNT_PATH = Path(os.environ.get("MODELS_MOUNT_PATH", "/mnt/models"))
WEIGHTS_ROOT = MOUNT_PATH / "weights"
MARKERS_ROOT = MOUNT_PATH / "markers"
HF_HOME_DIR = MOUNT_PATH / "hf_home"

MODEL_SPECS: dict[str, dict[str, Any]] = {
    "qwen-image-2.1-uncensored": {
        "repo_id": "Qwen/Qwen-Image-2.1",
        "extra_repo_id": "hletrd/Qwen-Image-2.1-Uncensored",
        "local_dir_name": "Qwen-Image-2.1",
        "extra_dir_name": "Qwen-Image-2.1-Uncensored-TE",
        "extra_allow_patterns": ["text_encoder/*"],
    },
    "qwen-image-2.1-official": {
        "repo_id": "Qwen/Qwen-Image-2.1",
        "extra_repo_id": None,
        "local_dir_name": "Qwen-Image-2.1",
        "extra_dir_name": None,
    },
    "flux-1-schnell": {
        "repo_id": "black-forest-labs/FLUX.1-schnell",
        "extra_repo_id": None,
        "local_dir_name": "FLUX.1-schnell",
        "extra_dir_name": None,
    },
    "wan2.1-t2v-1.3b": {
        "repo_id": "Wan-AI/Wan2.1-T2V-1.3B-Diffusers",
        "extra_repo_id": None,
        "local_dir_name": "Wan2.1-T2V-1.3B-Diffusers",
        "extra_dir_name": None,
    },
    "ltx-video": {
        "repo_id": "Lightricks/LTX-Video",
        "extra_repo_id": None,
        "local_dir_name": "LTX-Video",
        "extra_dir_name": None,
    },
}


def dir_size_bytes(path: Path) -> int:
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


def download_model(model_id: str) -> dict[str, Any]:
    if model_id not in MODEL_SPECS:
        raise ValueError(f"Unsupported model_id: {model_id}")

    t0 = time.time()
    os.environ["HF_HOME"] = str(HF_HOME_DIR)
    WEIGHTS_ROOT.mkdir(parents=True, exist_ok=True)
    MARKERS_ROOT.mkdir(parents=True, exist_ok=True)
    HF_HOME_DIR.mkdir(parents=True, exist_ok=True)

    spec = MODEL_SPECS[model_id]
    base_dest = WEIGHTS_ROOT / spec["local_dir_name"]
    base_dest.mkdir(parents=True, exist_ok=True)
    print(f"[GCS-Downloader] Pulling {spec['repo_id']} -> {base_dest}", flush=True)
    snapshot_download(repo_id=spec["repo_id"], local_dir=str(base_dest), max_workers=8)

    total_bytes = dir_size_bytes(base_dest)
    if spec.get("extra_repo_id") and spec.get("extra_dir_name"):
        extra_dest = WEIGHTS_ROOT / spec["extra_dir_name"]
        extra_dest.mkdir(parents=True, exist_ok=True)
        print(f"[GCS-Downloader] Pulling extra {spec['extra_repo_id']} -> {extra_dest}", flush=True)
        kwargs: dict[str, Any] = {
            "repo_id": spec["extra_repo_id"],
            "local_dir": str(extra_dest),
            "max_workers": 8,
        }
        if spec.get("extra_allow_patterns"):
            kwargs["allow_patterns"] = spec["extra_allow_patterns"]
        snapshot_download(**kwargs)
        total_bytes += dir_size_bytes(extra_dest)

    marker = MARKERS_ROOT / f"{model_id}.complete.json"
    payload = {
        "model_id": model_id,
        "repo_id": spec["repo_id"],
        "extra_repo_id": spec.get("extra_repo_id"),
        "bytes_on_disk": total_bytes,
        "gb": round(total_bytes / (1024**3), 2),
        "elapsed_sec": round(time.time() - t0, 1),
        "finished_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    }
    marker.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[GCS-Downloader] Complete: {payload}", flush=True)
    return payload


if __name__ == "__main__":
    target = os.environ.get("MODEL_ID") or (sys.argv[1] if len(sys.argv) > 1 else "qwen-image-2.1-uncensored")
    download_model(target)
