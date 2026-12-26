from __future__ import annotations

import datetime as dt
import hashlib
import json
import mimetypes
import uuid
from pathlib import Path
from typing import Any

from PIL import Image

from .config import (
    DRIVE_AVAILABLE,
    DRIVE_LEGACY_OUTPUTS_ROOT,
    DRIVE_ROOT,
    STUDIO_OUTPUTS_DIR,
    STUDIO_UPLOADS_DIR,
)
from .db import find_asset_by_local_path, insert_asset, utc_now_iso

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
VIDEO_EXTS = {".mp4", ".webm", ".mov"}
LEGACY_SUBDIRS = ("qwen_image_21", "qwen_image21_img2img", "t2i_qwen_image_2512")


def to_colab_drive_path(local_path: Path) -> str | None:
    if not DRIVE_AVAILABLE:
        return None
    try:
        rel = local_path.resolve().relative_to(DRIVE_ROOT.resolve())
        return "/content/drive/MyDrive/" + rel.as_posix()
    except Exception:
        return None


def probe_media_dimensions(path: Path, media_type: str) -> tuple[int | None, int | None]:
    if media_type != "image":
        return None, None
    try:
        with Image.open(path) as img:
            return int(img.width), int(img.height)
    except Exception:
        return None, None


def save_uploaded_reference(
    filename: str,
    content: bytes,
    content_type: str | None = None,
    workspace_id: str = "default",
) -> dict[str, Any]:
    STUDIO_UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    ext = Path(filename or "upload.png").suffix.lower()
    if ext not in IMAGE_EXTS:
        ext = ".png"
    asset_id = f"up_{uuid.uuid4().hex[:12]}"
    safe_name = f"{asset_id}{ext}"
    dest = STUDIO_UPLOADS_DIR / safe_name
    dest.write_bytes(content)
    width, height = probe_media_dimensions(dest, "image")
    mime = content_type or mimetypes.guess_type(str(dest))[0] or "image/png"
    return insert_asset(
        {
            "asset_id": asset_id,
            "job_id": None,
            "workspace_id": workspace_id or "default",
            "media_type": "image",
            "source": "upload",
            "task_type": "reference",
            "model_id": None,
            "prompt": filename,
            "params": {"original_filename": filename},
            "filename": safe_name,
            "local_path": str(dest),
            "drive_path": to_colab_drive_path(dest),
            "mime_type": mime,
            "file_size": len(content),
            "width": width,
            "height": height,
            "created_at": utc_now_iso(),
        }
    )


def save_studio_output(
    job: dict[str, Any],
    filename: str,
    content: bytes,
    media_type: str,
    drive_path_hint: str | None = None,
    width: int | None = None,
    height: int | None = None,
    duration_sec: float | None = None,
    is_demo: bool = False,
) -> dict[str, Any]:
    month_dir = STUDIO_OUTPUTS_DIR / dt.datetime.now().strftime("%Y-%m")
    month_dir.mkdir(parents=True, exist_ok=True)

    ext = Path(filename).suffix.lower()
    if media_type == "video" and ext not in VIDEO_EXTS:
        ext = ".mp4"
    elif media_type == "image" and ext not in IMAGE_EXTS:
        ext = ".png"

    asset_id = f"ast_{uuid.uuid4().hex[:12]}"
    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_name = f"{job['task_type']}_{ts}_{asset_id}{ext}"
    dest = month_dir / safe_name
    dest.write_bytes(content)

    if (width is None or height is None) and media_type == "image":
        w, h = probe_media_dimensions(dest, "image")
        width = width or w
        height = height or h

    mime = mimetypes.guess_type(str(dest))[0] or ("video/mp4" if media_type == "video" else "image/png")
    drive_path = drive_path_hint or to_colab_drive_path(dest)

    record = {
        "asset_id": asset_id,
        "job_id": job["job_id"],
        "workspace_id": job.get("workspace_id") or "default",
        "media_type": media_type,
        "source": "studio",
        "task_type": job["task_type"],
        "model_id": job["model_id"],
        "prompt": job["prompt"],
        "params": job.get("params") or {},
        "filename": safe_name,
        "local_path": str(dest),
        "drive_path": drive_path,
        "mime_type": mime,
        "file_size": len(content),
        "width": width,
        "height": height,
        "duration_sec": duration_sec,
        "favorite": False,
        "is_demo": is_demo,
        "created_at": utc_now_iso(),
    }

    # Write self-describing metadata sidecar to Google Drive so gallery is portable across machines
    sidecar = dest.with_suffix(dest.suffix + ".meta.json")
    try:
        sidecar.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass

    return insert_asset(record)


def scan_drive_gallery() -> dict[str, int]:
    """Index existing studio outputs (from sidecar metadata) and legacy Google Drive AI_outputs (read-only)."""
    indexed_studio = 0
    indexed_legacy = 0

    # 1. Scan studio outputs folder
    if STUDIO_OUTPUTS_DIR.exists():
        for fp in STUDIO_OUTPUTS_DIR.rglob("*"):
            if not fp.is_file():
                continue
            ext = fp.suffix.lower()
            if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
                continue
            if find_asset_by_local_path(str(fp)):
                continue
            media_type = "video" if ext in VIDEO_EXTS else "image"
            sidecar = fp.with_suffix(fp.suffix + ".meta.json")
            meta: dict[str, Any] = {}
            if sidecar.exists():
                try:
                    meta = json.loads(sidecar.read_text(encoding="utf-8"))
                except Exception:
                    meta = {}
            width, height = probe_media_dimensions(fp, media_type)
            mtime = dt.datetime.fromtimestamp(fp.stat().st_mtime, tz=dt.timezone.utc).isoformat(timespec="seconds")
            aid = meta.get("asset_id") or ("drv_" + hashlib.sha1(str(fp).encode("utf-8")).hexdigest()[:12])
            insert_asset(
                {
                    "asset_id": aid,
                    "job_id": meta.get("job_id"),
                    "workspace_id": meta.get("workspace_id") or "default",
                    "media_type": media_type,
                    "source": "studio",
                    "task_type": meta.get("task_type") or ("t2v" if media_type == "video" else "t2i"),
                    "model_id": meta.get("model_id") or "qwen-image-2.1-uncensored",
                    "prompt": meta.get("prompt") or fp.stem,
                    "params": meta.get("params") or {},
                    "filename": fp.name,
                    "local_path": str(fp),
                    "drive_path": meta.get("drive_path") or to_colab_drive_path(fp),
                    "mime_type": mimetypes.guess_type(str(fp))[0]
                    or ("video/mp4" if media_type == "video" else "image/png"),
                    "file_size": fp.stat().st_size,
                    "width": meta.get("width") or width,
                    "height": meta.get("height") or height,
                    "duration_sec": meta.get("duration_sec"),
                    "favorite": bool(meta.get("favorite", False)),
                    "is_demo": bool(meta.get("is_demo", False)),
                    "created_at": meta.get("created_at") or mtime,
                }
            )
            indexed_studio += 1

    # 2. Read-only index of user's existing legacy AI_outputs (qwen_image_21, qwen_image21_img2img, etc.)
    if DRIVE_LEGACY_OUTPUTS_ROOT.exists():
        for sub in LEGACY_SUBDIRS:
            subdir = DRIVE_LEGACY_OUTPUTS_ROOT / sub
            if not subdir.exists():
                continue
            for fp in subdir.iterdir():
                if not fp.is_file():
                    continue
                ext = fp.suffix.lower()
                if ext not in IMAGE_EXTS and ext not in VIDEO_EXTS:
                    continue
                if find_asset_by_local_path(str(fp)):
                    continue
                media_type = "video" if ext in VIDEO_EXTS else "image"
                task_type = "i2i" if "img2img" in sub else "t2i"
                width, height = probe_media_dimensions(fp, media_type)
                mtime = dt.datetime.fromtimestamp(fp.stat().st_mtime, tz=dt.timezone.utc).isoformat(timespec="seconds")
                aid = "leg_" + hashlib.sha1(str(fp).encode("utf-8")).hexdigest()[:12]
                insert_asset(
                    {
                        "asset_id": aid,
                        "job_id": None,
                        "media_type": media_type,
                        "source": "legacy_drive",
                        "task_type": task_type,
                        "model_id": "qwen-image-2.1-uncensored",
                        "prompt": f"云盘历史作品 · {sub}/{fp.name}",
                        "params": {"legacy_folder": sub},
                        "filename": fp.name,
                        "local_path": str(fp),
                        "drive_path": to_colab_drive_path(fp),
                        "mime_type": mimetypes.guess_type(str(fp))[0] or "image/png",
                        "file_size": fp.stat().st_size,
                        "width": width,
                        "height": height,
                        "created_at": mtime,
                    }
                )
                indexed_legacy += 1

    return {"indexed_studio": indexed_studio, "indexed_legacy": indexed_legacy}
