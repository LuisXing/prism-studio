from __future__ import annotations

import asyncio
import io
import textwrap
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from .db import get_asset, update_job, utc_now_iso
from .storage import save_studio_output


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        r"C:\Windows\Fonts\msyh.ttc",
        r"C:\Windows\Fonts\msyhbd.ttc",
        r"C:\Windows\Fonts\simhei.ttf",
        r"C:\Windows\Fonts\arial.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def render_demo_preview_png(job: dict[str, Any], width: int, height: int) -> bytes:
    """Create a transparently labeled DEMO preview storyboard image when no real GPU is online.
    Strictly marked as DEMO so it is never mistaken for real model output.
    """
    w = max(512, min(1280, int(width)))
    h = max(512, min(1280, int(height)))
    img = Image.new("RGB", (w, h), (13, 16, 24))
    draw = ImageDraw.Draw(img)

    # Subtle studio gradient backdrop
    for y in range(h):
        t = y / max(1, h - 1)
        r = int(14 + 26 * t)
        g = int(18 + 20 * (1 - abs(t - 0.5) * 2))
        b = int(32 + 44 * (1 - t))
        draw.line([(0, y), (w, y)], fill=(r, g, b))

    # Subtle translucent studio grid
    step = 64
    grid_overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(grid_overlay)
    for x in range(0, w, step):
        gdraw.line([(x, 0), (x, h)], fill=(120, 145, 210, 22), width=1)
    for y in range(0, h, step):
        gdraw.line([(0, y), (w, y)], fill=(120, 145, 210, 22), width=1)
    img = Image.alpha_composite(img.convert("RGBA"), grid_overlay).convert("RGB")
    draw = ImageDraw.Draw(img)

    # If I2I/I2V has reference image, inset thumbnail on top-right
    input_ids = job.get("input_asset_ids") or []
    if input_ids:
        ref = get_asset(input_ids[0])
        if ref and Path(ref["local_path"]).exists():
            try:
                with Image.open(ref["local_path"]) as rimg:
                    rimg = rimg.convert("RGB")
                    thumb_w = min(220, w // 3)
                    rimg.thumbnail((thumb_w, thumb_w))
                    tx = w - rimg.width - 36
                    ty = 36
                    draw.rectangle([tx - 3, ty - 3, tx + rimg.width + 3, ty + rimg.height + 3], outline=(110, 160, 255), width=2)
                    img.paste(rimg, (tx, ty))
            except Exception:
                pass

    title_font = _load_font(28)
    badge_font = _load_font(18)
    body_font = _load_font(20)
    small_font = _load_font(16)

    # Prominent DEMO badge
    draw.rounded_rectangle([32, 32, 360, 74], radius=10, fill=(217, 119, 6))
    draw.text((48, 42), "DEMO 演示占位图 · 未连接真实 GPU", fill=(255, 255, 255), font=badge_font)

    task_labels = {
        "t2i": "文生图 (Text-to-Image)",
        "i2i": "图生图 (Image-to-Image)",
        "t2v": "文生视频关键帧预览 (T2V)",
        "i2v": "图生视频关键帧预览 (I2V)",
    }
    draw.text((36, 98), f"Prism Studio · {task_labels.get(job['task_type'], job['task_type'])}", fill=(241, 245, 249), font=title_font)
    draw.text((36, 142), f"目标模型：{job['model_id']}   |   目标画幅：{width} × {height}", fill=(148, 163, 184), font=small_font)

    draw.line([(36, 178), (w - 36, 178)], fill=(51, 65, 85), width=1)

    prompt_text = job.get("prompt") or ""
    wrapped = textwrap.wrap(prompt_text, width=max(20, (w - 80) // 22))[:10]
    y_cursor = 200
    draw.text((36, y_cursor), "提示词 Prompt：", fill=(96, 165, 250), font=small_font)
    y_cursor += 30
    for line in wrapped:
        draw.text((36, y_cursor), line, fill=(226, 232, 240), font=body_font)
        y_cursor += 32

    footer_y = h - 72
    draw.rounded_rectangle([32, footer_y - 12, w - 32, h - 24], radius=10, fill=(15, 23, 42), outline=(51, 65, 85), width=1)
    draw.text(
        (48, footer_y),
        "提示：在 Colab 运行 PrismStudio_Colab_Worker.ipynb 后，相同前端操作将自动走真实 A100/L4 GPU 推理。",
        fill=(148, 163, 184),
        font=small_font,
    )

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


async def run_demo_job(job: dict[str, Any]) -> None:
    """Simulate pipeline progression asynchronously for frontend UI walkthrough when no Colab GPU is attached."""
    stages = [
        (15, "[DEMO 演示模式] 检查云盘模型配置与画幅参数"),
        (45, "[DEMO 演示模式] 模拟推理步进（当前未连接真实 GPU）"),
        (80, "[DEMO 演示模式] 合成带标识的预览样张并写入 Google 云盘"),
    ]
    update_job(job["job_id"], status="running", started_at=utc_now_iso(), progress=10, stage_text=stages[0][1])
    for pct, text in stages:
        await asyncio.sleep(0.55)
        update_job(job["job_id"], progress=pct, stage_text=text)

    params = job.get("params") or {}
    width = int(params.get("width") or 1024)
    height = int(params.get("height") or 1024)
    png_bytes = render_demo_preview_png(job, width, height)
    asset = save_studio_output(
        job=job,
        filename=f"demo_{job['job_id']}.png",
        content=png_bytes,
        media_type="image",
        width=width,
        height=height,
        is_demo=True,
    )
    update_job(
        job["job_id"],
        status="completed",
        progress=100,
        stage_text="DEMO 预览图已生成并存入云盘（接入 Colab 后将自动出真实成片）",
        output_asset_id=asset["asset_id"],
        finished_at=utc_now_iso(),
    )
