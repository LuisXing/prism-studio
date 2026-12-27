from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from .config import DRIVE_AVAILABLE, DRIVE_MARKERS_ROOT, DRIVE_MODELS_ROOT, DRIVE_ROOT

# Verified open-source models (existing weights on Drive + ready-to-pull slots)
MODEL_CATALOG: list[dict[str, Any]] = [
    {
        "id": "qwen-image-2.1-uncensored",
        "name": "Qwen-Image 2.1 · 去审查全能版",
        "short_name": "Qwen-Image 2.1 去审查",
        "family": "Qwen-Image",
        "tasks": ["t2i", "i2i"],
        "uncensored": True,
        "recommended": True,
        "pipeline_kind": "qwen_image_21_uncensored",
        "repo_id": "Qwen/Qwen-Image-2.1",
        "extra_repo_id": "hletrd/Qwen-Image-2.1-Uncensored",
        "local_dir_name": "Qwen-Image-2.1",
        "extra_dir_name": "Qwen-Image-2.1-Uncensored-TE",
        "marker_files": [
            "Qwen__Qwen-Image-2.1__bf16.complete.json",
            "hletrd__Qwen-Image-2.1-Uncensored__text_encoder_only.complete.json",
        ],
        "est_disk_gb": 47.2,
        "min_vram_gb": 24,
        "recommended_gpu": "A100-40GB / L4-24GB (CPU Offload)",
        "capabilities": ["文生图", "多图编辑", "原生透明底 RGBA", "中英文精准排版"],
        "default_steps": 36,
        "min_steps": 12,
        "max_steps": 60,
        "supports_rgba": True,
        "max_ref_images": 10,
        "description": "复用云盘现成 Qwen-Image-2.1 主干 + 去审查 Qwen3-VL 文本编码器，零额外下载即可实跑文生图、多参考图编辑与透明通道贴纸。",
    },
    {
        "id": "qwen-image-2.1-official",
        "name": "Qwen-Image 2.1 · 官方原版",
        "short_name": "Qwen-Image 2.1 官方",
        "family": "Qwen-Image",
        "tasks": ["t2i", "i2i"],
        "uncensored": False,
        "recommended": False,
        "pipeline_kind": "qwen_image_21_official",
        "repo_id": "Qwen/Qwen-Image-2.1",
        "extra_repo_id": None,
        "local_dir_name": "Qwen-Image-2.1",
        "extra_dir_name": None,
        "marker_files": ["Qwen__Qwen-Image-2.1__bf16.complete.json"],
        "est_disk_gb": 30.9,
        "min_vram_gb": 24,
        "recommended_gpu": "A100-40GB / L4-24GB (CPU Offload)",
        "capabilities": ["文生图", "多图编辑", "原生透明底 RGBA", "中英文精准排版"],
        "default_steps": 36,
        "min_steps": 12,
        "max_steps": 60,
        "supports_rgba": True,
        "max_ref_images": 10,
        "description": "使用云盘内已有 Qwen-Image-2.1 官方原版编码器，无需额外占用空间，适合与去审查版做 A/B 质感对比。",
    },
    {
        "id": "flux-1-schnell",
        "name": "FLUX.1-schnell · 4步极速写实",
        "short_name": "FLUX.1-schnell",
        "family": "FLUX",
        "tasks": ["t2i", "i2i"],
        "uncensored": True,
        "recommended": False,
        "pipeline_kind": "flux_schnell",
        "repo_id": "black-forest-labs/FLUX.1-schnell",
        "extra_repo_id": None,
        "local_dir_name": "FLUX.1-schnell",
        "extra_dir_name": None,
        "marker_files": ["black-forest-labs__FLUX.1-schnell__bf16.complete.json"],
        "est_disk_gb": 31.4,
        "min_vram_gb": 16,
        "recommended_gpu": "L4-24GB / A100-40GB",
        "capabilities": ["4-8步极速出图", "写实摄影质感", "Apache-2.0 商用友好"],
        "default_steps": 4,
        "min_steps": 1,
        "max_steps": 12,
        "supports_rgba": False,
        "max_ref_images": 1,
        "description": "Apache-2.0 开源无内置滤镜极速出图模型，4 步即可出高清图，适合自媒体批量抽卡测封面。点击可由 Colab 一键拉取到云盘。",
    },
    {
        "id": "wan2.1-t2v-1.3b",
        "name": "Wan2.1-T2V-1.3B · 轻量高速文生视频",
        "short_name": "Wan2.1 1.3B 视频",
        "family": "Wan2.1",
        "tasks": ["t2v"],
        "uncensored": True,
        "recommended": True,
        "pipeline_kind": "wan_t2v",
        "repo_id": "Wan-AI/Wan2.1-T2V-1.3B-Diffusers",
        "extra_repo_id": None,
        "local_dir_name": "Wan2.1-T2V-1.3B-Diffusers",
        "extra_dir_name": None,
        "marker_files": ["Wan-AI__Wan2.1-T2V-1.3B-Diffusers__bf16.complete.json"],
        "est_disk_gb": 27.0,
        "min_vram_gb": 16,
        "recommended_gpu": "T4-16GB / L4-24GB / A100-40GB",
        "capabilities": ["文生视频", "480P 流畅动态", "小体积省云盘", "Apache-2.0"],
        "default_steps": 30,
        "min_steps": 15,
        "max_steps": 50,
        "supports_rgba": False,
        "max_ref_images": 0,
        "default_fps": 16,
        "default_frames": 49,
        "description": "轻量高速开源文生视频模型（含 UMT5 文本编码器约 ~14.5 GB），无商业审查，T4/L4/A100 均可流畅生成 3–5 秒短视频素材。",
    },
    {
        "id": "ltx-video",
        "name": "LTX-Video · 极速文生/图生视频双栖",
        "short_name": "LTX-Video 双栖",
        "family": "LTX-Video",
        "tasks": ["t2v", "i2v"],
        "uncensored": True,
        "recommended": True,
        "pipeline_kind": "ltx_video",
        "repo_id": "Lightricks/LTX-Video",
        "extra_repo_id": None,
        "local_dir_name": "LTX-Video",
        "extra_dir_name": None,
        "marker_files": ["Lightricks__LTX-Video__bf16.complete.json"],
        "est_disk_gb": 26.5,
        "min_vram_gb": 16,
        "recommended_gpu": "L4-24GB / A100-40GB",
        "capabilities": ["文生视频", "首帧图生视频", "极速出片", "电影运镜"],
        "default_steps": 30,
        "min_steps": 15,
        "max_steps": 50,
        "supports_rgba": False,
        "max_ref_images": 1,
        "default_fps": 24,
        "default_frames": 65,
        "description": "一套权重同时打通文生视频与图生视频，推理速度极快，适合把刚生成的封面图直接动起来做成抖音/小红书动效视频。",
    },
    {
        "id": "wan2.1-i2v-14b-480p",
        "name": "Wan2.1-I2V-14B-480P · 旗舰图生视频",
        "short_name": "Wan2.1 14B 图生视频",
        "family": "Wan2.1",
        "tasks": ["i2v"],
        "uncensored": True,
        "recommended": False,
        "pipeline_kind": "wan_i2v",
        "repo_id": "Wan-AI/Wan2.1-I2V-14B-480P-Diffusers",
        "extra_repo_id": None,
        "local_dir_name": "Wan2.1-I2V-14B-480P-Diffusers",
        "extra_dir_name": None,
        "marker_files": ["Wan-AI__Wan2.1-I2V-14B-480P-Diffusers__bf16.complete.json"],
        "est_disk_gb": 83.9,
        "min_vram_gb": 40,
        "recommended_gpu": "A100-40GB (CPU Offload) / A100-80GB",
        "capabilities": ["旗舰级图生视频", "主体一致性强", "大幅自然运动"],
        "default_steps": 30,
        "min_steps": 15,
        "max_steps": 50,
        "supports_rgba": False,
        "max_ref_images": 1,
        "default_fps": 16,
        "default_frames": 49,
        "description": "14B 旗舰级开源图生视频模型，物理光影与人物动态还原极佳；需预留 ~34 GB 云盘空间并建议在 A100 节点运行。",
    },
    {
        "id": "minimax-h3",
        "name": "MiniMax-H3 · 去审查音画同步视频",
        "short_name": "MiniMax-H3 去审查音画",
        "family": "MiniMax-H3",
        "tasks": ["t2v", "i2v"],
        "uncensored": True,
        "recommended": True,
        "pipeline_kind": "minimax_h3",
        "repo_id": "MiniMaxAI/MiniMax-H3",
        "extra_repo_id": "huihui-ai/Huihui-Qwen3-VL-32B-Instruct-abliterated",
        "local_dir_name": "MiniMax-H3",
        "extra_dir_name": "Huihui-Qwen3-VL-32B-Instruct-abliterated",
        "marker_files": [
            "MiniMaxAI__MiniMax-H3__fl2va.complete.json",
            "huihui-ai__Huihui-Qwen3-VL-32B-Instruct-abliterated.complete.json",
        ],
        "est_disk_gb": 134.1,
        "min_vram_gb": 40,
        "recommended_gpu": "A100-80GB (BF16 Offload) / A100-40GB (INT8 流式卸载)",
        "capabilities": ["去审查 64层文本编码器", "原生 32kHz 立体声", "文生视频", "首尾帧图生视频", "5–15秒 24fps"],
        "default_steps": 25,
        "min_steps": 10,
        "max_steps": 50,
        "supports_rgba": False,
        "max_ref_images": 2,
        "default_fps": 24,
        "default_frames": 124,
        "description": "MiniMax 开源旗舰全模态音画同步视频模型（已替换为完整 64 层去审查 Qwen3-VL-32B 文本编码器，跳过原版审查编码器零冗余下载，总计 ~134 GB，仅需 A100）：单次去噪原生同步生成 24fps 电影画面与 32kHz 立体声对白/音效，支持文生视频及首尾帧图生视频。",
    },
    {
        "id": "qwen3-8b-uncensored",
        "name": "Qwen3-8B · 去审查极速对话版（标准档）",
        "short_name": "Qwen3-8B 去审查 (标准档)",
        "family": "Qwen3-LLM",
        "tasks": ["chat"],
        "uncensored": True,
        "recommended": True,
        "llm_tier": "standard",
        "pipeline_kind": "llm_chat",
        "repo_id": "huihui-ai/Huihui-Qwen3-8B-abliterated-v2",
        "extra_repo_id": None,
        "local_dir_name": "Huihui-Qwen3-8B-abliterated-v2",
        "extra_dir_name": None,
        "marker_files": ["huihui-ai__Huihui-Qwen3-8B-abliterated-v2.complete.json"],
        "est_disk_gb": 15.3,
        "min_vram_gb": 12,
        "recommended_gpu": "T4-16GB (4-bit) / L4-24GB (8-bit/BF16)",
        "capabilities": ["中英文无审查对话", "自媒体文案/脚本", "生图提示词扩写", "支持深度思考"],
        "default_steps": 1,
        "min_steps": 1,
        "max_steps": 1,
        "supports_rgba": False,
        "max_ref_images": 0,
        "description": "标准档开源去审查文字大模型（8.2B）：适配 T4 16GB / L4 24GB 显卡，下载极快（~16.4 GB），支持多轮自由创作、自媒体脚本与一键生成画面提示词。",
    },
    {
        "id": "qwen3.8-27b-uncensored",
        "name": "Qwen3.8-27B · 去审查旗舰对话版（旗舰档）",
        "short_name": "Qwen3.8-27B 去审查 (旗舰档)",
        "family": "Qwen3-LLM",
        "tasks": ["chat"],
        "uncensored": True,
        "recommended": True,
        "llm_tier": "flagship",
        "pipeline_kind": "llm_chat",
        "repo_id": "huihui-ai/Huihui-Qwen3.8-27B-abliterated",
        "extra_repo_id": None,
        "local_dir_name": "Huihui-Qwen3.8-27B-abliterated",
        "extra_dir_name": None,
        "marker_files": ["huihui-ai__Huihui-Qwen3.8-27B-abliterated.complete.json"],
        "est_disk_gb": 51.8,
        "min_vram_gb": 24,
        "recommended_gpu": "A100-80GB (满血BF16) / A100-40GB (8-bit) / L4-24GB (4-bit)",
        "capabilities": ["27B 旗舰文笔", "深度推理思考", "长文/小说/脚本", "中英文无审查"],
        "default_steps": 1,
        "min_steps": 1,
        "max_steps": 1,
        "supports_rgba": False,
        "max_ref_images": 0,
        "description": "旗舰档开源去审查文字大模型（27.8B）：自动匹配 A100 40GB / 80GB 显卡（80GB 满血 BF16、40GB 8-bit 整卡、L4 24GB 4-bit 兜底），适合高水准长文案、深度推演与创意写作。",
    },
]

MODEL_MAP: dict[str, dict[str, Any]] = {m["id"]: m for m in MODEL_CATALOG}

# Image & video resolution presets tailored for self-media platforms
IMAGE_RESOLUTIONS: dict[str, dict[str, Any]] = {
    "1:1_1k": {"label": "1:1 方形极速", "platform": "通用头像 / 公众号配图", "width": 1024, "height": 1024},
    "3:4_1k": {"label": "3:4 竖版极速", "platform": "小红书封面首选", "width": 1088, "height": 1472},
    "9:16_1k": {"label": "9:16 全屏竖版", "platform": "抖音 / 快手 / Reels", "width": 896, "height": 1600},
    "16:9_1k": {"label": "16:9 横版宽屏", "platform": "B站 / YouTube 封面", "width": 1600, "height": 896},
    "4:3_1k": {"label": "4:3 经典横版", "platform": "图文插画 / PPT", "width": 1472, "height": 1088},
    "1:1_2k": {"label": "1:1 2K 精修", "platform": "高精商业主图", "width": 2048, "height": 2048},
    "3:4_2k": {"label": "3:4 2K 精修", "platform": "小红书高清精修", "width": 1792, "height": 2400},
    "16:9_2k": {"label": "16:9 2K 宽屏", "platform": "横版精修海报", "width": 2752, "height": 1536},
}

VIDEO_RESOLUTIONS: dict[str, dict[str, Any]] = {
    "16:9_480p": {"label": "16:9 横屏 480P", "platform": "B站 / 电影分镜", "width": 832, "height": 480},
    "9:16_480p": {"label": "9:16 竖屏 480P", "platform": "抖音 / 小红书短视频", "width": 480, "height": 832},
    "1:1_512": {"label": "1:1 方形动效", "platform": "信息流广告 / 动图", "width": 512, "height": 512},
    "16:9_h3": {"label": "16:9 音画 544P (H3 推荐)", "platform": "MiniMax-H3 极速横屏", "width": 960, "height": 544},
    "9:16_h3": {"label": "9:16 音画 544P (H3 推荐)", "platform": "MiniMax-H3 极速竖屏", "width": 544, "height": 960},
    "16:9_768p": {"label": "16:9 高清 768P (H3 原生)", "platform": "MiniMax-H3 高清电影", "width": 1344, "height": 768},
    "16:9_ltx": {"label": "16:9 LTX 宽屏", "platform": "LTX-Video 推荐", "width": 768, "height": 512},
    "9:16_ltx": {"label": "9:16 LTX 竖屏", "platform": "LTX-Video 竖屏", "width": 512, "height": 768},
}

# Compute tiers shown in frontend GPU Selector (honest distinction between live Colab & future cloud APIs)
GPU_TIERS: list[dict[str, Any]] = [
    {
        "tier_id": "colab-a100-40",
        "name": "NVIDIA A100 · 40GB",
        "provider": "colab",
        "vram_gb": 40,
        "badge": "当前账号可用",
        "suitable_for": ["文生图 2K", "多图编辑", "Wan2.1 14B 图生视频"],
        "provisioning_mode": "manual_attach",
        "note": "Colab 开发者端开启 A100 运行时后自动在线注册，前端可直接点选路由与切换模型。",
    },
    {
        "tier_id": "colab-l4-24",
        "name": "NVIDIA L4 · 24GB",
        "provider": "colab",
        "vram_gb": 24,
        "badge": "高性价比生图",
        "suitable_for": ["Qwen-Image Offload", "FLUX.1-schnell", "LTX-Video"],
        "provisioning_mode": "manual_attach",
        "note": "适合常驻跑图和轻量视频，算力单元消耗明显低于 A100。",
    },
    {
        "tier_id": "colab-t4-16",
        "name": "NVIDIA T4 · 16GB",
        "provider": "colab",
        "vram_gb": 16,
        "badge": "轻量测试卡",
        "suitable_for": ["Wan2.1 1.3B 视频", "FLUX 轻量抽卡"],
        "provisioning_mode": "manual_attach",
        "note": "适合低成本调试和 1.3B 轻量视频验证。",
    },
    {
        "tier_id": "cloud-4090-24",
        "name": "RTX 4090 · 24GB (按秒弹性)",
        "provider": "runpod_autodl",
        "vram_gb": 24,
        "badge": "商用扩展槽位",
        "suitable_for": ["对外接单高并发出图", "秒级冷启动"],
        "provisioning_mode": "api_autoscale_slot",
        "note": "后续正式对外收费时接入 RunPod / AutoDL / Modal API Key，前端即可全自动拉起与释放。",
    },
    {
        "tier_id": "cloud-a100-80",
        "name": "NVIDIA A100 · 80GB / H100 (按秒弹性)",
        "provider": "modal",
        "vram_gb": 80,
        "badge": "商用扩展槽位",
        "suitable_for": ["14B 视频整卡极速渲染", "2K 批量直出"],
        "provisioning_mode": "api_autoscale_slot",
        "note": "接入 Modal Serverless GPU 后可实现 0 闲置费、按秒计费与多客户并发队列。",
    },
]

# Self-media workflow prompt presets
MEDIA_PRESETS: list[dict[str, Any]] = [
    {
        "id": "xhs-cover",
        "task_type": "t2i",
        "title": "小红书高点击封面",
        "tag": "小红书 · 3:4",
        "aspect": "3:4_1k",
        "prompt": "极简奶油侘寂风桌面静物摄影，一杯冰美式咖啡与翻开的极简设计杂志放在暖白色亚麻桌布上，斜射的午后自然窗影，顶部留白处排版精致黑体中文标题「普通人如何靠AI提效10倍」，电影感柔光，哈苏中画幅实拍质感，高细节。",
        "negative_prompt": "低画质，模糊，乱码文字，塑料感，过度锐化，杂乱背景，畸形",
    },
    {
        "id": "ecom-sticker",
        "task_type": "t2i",
        "title": "透明底电商贴纸 (RGBA)",
        "tag": "透明通道 · 1:1",
        "aspect": "1:1_1k",
        "rgba": True,
        "prompt": "This is an RGBA image with transparency. 一只戴着复古墨镜和银色耳机的潮玩橘猫3D盲盒手办，柔和商业影棚打光，干净利落边缘，高精材质细节。The image has alpha channel and the background is transparent.",
        "negative_prompt": "杂乱背景，锯齿边缘，模糊，畸形",
    },
    {
        "id": "portrait-editorial",
        "task_type": "t2i",
        "title": "电影感写实人像大片",
        "tag": "人像 · 3:4",
        "aspect": "3:4_1k",
        "prompt": "25岁东亚女性时尚编辑在雨后东京街头霓虹灯光下回头微笑，身穿剪裁利落的深灰色羊毛大衣，湿润路面反射暖橙与青蓝色霓虹光斑，85mm f/1.4 浅景深，柯达胶片颗粒质感，真实皮肤纹理，自然发丝细节。",
        "negative_prompt": "蜡像皮肤，过度磨皮，AI塑料脸，畸形手指，肢体比例错误，过饱和",
    },
    {
        "id": "i2i-scene-swap",
        "task_type": "i2i",
        "title": "商品/人像一键换场景",
        "tag": "图生图 · 编辑",
        "aspect": "3:4_1k",
        "prompt": "保持参考图中主体人物/产品的外观、五官与材质细节完全一致，将背景替换为高级极简落日海滩露台，金色日落逆光勾勒发丝和轮廓，自然真实环境光融合，高级商业广告大片质感。",
        "negative_prompt": "主体变形，贴图感，光影割裂，模糊",
    },
    {
        "id": "t2v-cinematic",
        "task_type": "t2v",
        "title": "抖音电影感慢推运镜",
        "tag": "文生视频 · 9:16",
        "aspect": "9:16_480p",
        "prompt": "电影级慢动作推进镜头，清晨薄雾笼罩的江南古镇石板桥，暖金色晨光穿过柳枝洒在水面波纹上，一叶乌篷船缓缓划过水面荡开涟漪，高动态范围光影，自然流畅运动。",
        "negative_prompt": "画面闪烁，物体突然形变，果冻效应，低帧率卡顿，模糊",
    },
    {
        "id": "i2v-animate",
        "task_type": "i2v",
        "title": "静态封面转动态大片",
        "tag": "图生视频 · 首帧驱动",
        "aspect": "9:16_480p",
        "prompt": "镜头缓慢平滑向前推进，画面中的微风轻轻吹动人物发丝与衣角，背景光斑柔和流动，人物自然眨眼并露出极轻微的呼吸感，保持首帧构图与画质完全一致。",
        "negative_prompt": "脸部崩坏，剧烈抖动，画面闪烁，背景扭曲",
    },
    {
        "id": "h3-audio-video",
        "task_type": "t2v",
        "title": "H3 音画同步电影片段",
        "tag": "MiniMax-H3 · 带声效",
        "aspect": "16:9_h3",
        "prompt": "电影感中景慢推，深夜雨中的东京拉面小馆暖黄灯光映在玻璃窗上，滚烫的骨汤倒进陶瓷碗升腾起热气，伴随细密的雨滴敲打雨棚声、厨房锅铲轻响与低沉舒缓的爵士背景乐。",
        "negative_prompt": "",
    },
]


def _check_local_model_ready(model: dict[str, Any]) -> dict[str, Any]:
    """Inspect mounted Google Drive weights & markers without reading large binary tensors."""
    if not DRIVE_AVAILABLE:
        return {"drive_ready": False, "drive_path": None, "marker_verified": False}

    base_dir = DRIVE_MODELS_ROOT / model["local_dir_name"]
    base_exists = base_dir.exists() and any(base_dir.iterdir()) if base_dir.exists() else False

    extra_ok = True
    if model.get("extra_dir_name"):
        extra_dir = DRIVE_MODELS_ROOT / model["extra_dir_name"]
        extra_ok = extra_dir.exists() and any(extra_dir.iterdir()) if extra_dir.exists() else False

    markers = model.get("marker_files") or []
    marker_ok = bool(markers) and all((DRIVE_MARKERS_ROOT / m).exists() for m in markers)

    # Read actual bytes from marker files when available
    recorded_bytes = 0
    for m in markers:
        mp = DRIVE_MARKERS_ROOT / m
        if mp.exists():
            try:
                data = json.loads(mp.read_text(encoding="utf-8"))
                recorded_bytes += int(data.get("bytes_on_disk") or 0)
            except Exception:
                pass

    return {
        "drive_ready": bool(base_exists and extra_ok),
        "marker_verified": marker_ok,
        "drive_path": f"/content/drive/MyDrive/AI_models/weights/{model['local_dir_name']}",
        "recorded_gb": round(recorded_bytes / (1024**3), 2) if recorded_bytes else None,
    }


def get_enriched_models(
    online_workers: list[dict[str, Any]],
    modal_volume_models: list[str] | None = None,
    modal_sizes_gb: dict[str, float] | None = None,
    modal_deployed: bool = False,
    colab_api_ready: bool = False,
    colab_drive_models: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Combine static model metadata, local Drive inspection, Colab API Drive cache, Modal Volume state, and live workers."""
    modal_set = set(modal_volume_models or [])
    colab_drive_set = set(colab_drive_models or [])
    sizes_map = modal_sizes_gb or {}
    has_colab = any(w.get("provider") not in ("modal", "colab_auto") and w.get("status") != "offline" for w in online_workers)
    has_colab_auto = colab_api_ready and any(w.get("provider") == "colab_auto" for w in online_workers)
    has_modal = modal_deployed and any(w.get("provider") == "modal" and w.get("status") != "offline" for w in online_workers)

    worker_installed: set[str] = set()
    loaded_by: dict[str, list[str]] = {}
    for w in online_workers:
        if w.get("status") == "offline":
            continue
        for mid in w.get("installed_models") or []:
            worker_installed.add(mid)
        lm = w.get("loaded_model_id")
        if lm:
            loaded_by.setdefault(lm, []).append(w["name"])

    enriched: list[dict[str, Any]] = []
    for m in MODEL_CATALOG:
        local_info = _check_local_model_ready(m)
        drive_ready = (
            local_info["drive_ready"]
            or (m["id"] in colab_drive_set)
            or (has_colab and m["id"] in worker_installed)
        )
        modal_ready = m["id"] in modal_set
        if has_colab_auto or (has_colab and colab_api_ready):
            # Headless Colab API workers can load from Drive API or auto-pull from HuggingFace directly to NVMe
            is_ready = True
        elif has_modal and not has_colab:
            is_ready = modal_ready
        elif has_colab and not has_modal:
            is_ready = drive_ready
        elif has_modal and has_colab:
            is_ready = modal_ready or drive_ready
        else:
            is_ready = modal_ready or drive_ready

        enriched.append(
            {
                **m,
                "drive_ready": drive_ready,
                "modal_ready": modal_ready,
                "modal_gb": sizes_map.get(m["id"]),
                "is_ready": is_ready,
                "marker_verified": local_info["marker_verified"],
                "drive_path": local_info["drive_path"],
                "recorded_gb": local_info["recorded_gb"],
                "loaded_on_workers": loaded_by.get(m["id"], []),
            }
        )
    return enriched


def get_drive_storage_summary() -> dict[str, Any]:
    if not DRIVE_AVAILABLE:
        return {
            "mounted": False,
            "drive_root": str(DRIVE_ROOT),
            "used_gb": None,
            "free_gb": None,
            "total_gb": None,
        }
    try:
        du = shutil.disk_usage(str(DRIVE_ROOT))
        return {
            "mounted": True,
            "drive_root": str(DRIVE_ROOT),
            "used_gb": round(du.used / (1024**3), 2),
            "free_gb": round(du.free / (1024**3), 2),
            "total_gb": round(du.total / (1024**3), 2),
        }
    except OSError:
        return {
            "mounted": False,
            "drive_root": str(DRIVE_ROOT),
            "used_gb": None,
            "free_gb": None,
            "total_gb": None,
        }
