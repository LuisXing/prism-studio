# Prism Studio · 自媒体 AI 视觉创作工作站

面向客户的深色 AI 视觉创作工作站，支持 **文生图（T2I）/ 图生图与多图编辑（I2I）/ 文生视频（T2V）/ 图生视频（I2V）**，集成开源去审查图像与视频模型、云端作品库持久化，以及 **Google Colab 官方 API (`colaboratory.googleapis.com/v1beta`) 全自动无头开关机调度**。

> 前端客户端（`/`）与开发者运维后台（`/admin`）严格隔离：客户全程在前端选显卡、换模型、生成与管理云端作品，不暴露任何 Colab、开发者配置或底层账号信息。

---

## 核心特性

- **五合一视觉 + 文字创作工作台（`/`）**：
  - 支持 **T2I 文生图**、**I2I 多参考图编辑**、**T2V 文生视频**、**I2V 首帧图生视频**、**原生透明通道 RGBA PNG** 与 **无审查 AI 文字对话（Chat）**。
  - 视觉与音画模型：`Qwen-Image 2.1`（官方 / 去审查版）、`FLUX.1-schnell`、`MiniMax-H3`（A100 去审查 64 层编码器 + 32kHz 音画同步文生/首尾帧图生视频）、`Wan2.1-T2V-1.3B`、`LTX-Video`、`Wan2.1-I2V-14B`；默认支持 **BF16 → 8-bit 量化（`bitsandbytes` / `torchao`）** 与临时盘自动缓存清理。
  - 文字大模型（按当前显卡自动匹配两档）：
    - **标准档**：`Huihui-Qwen3-8B-abliterated-v2`（适配 T4 16GB 4-bit / L4 24GB 8-bit）
    - **旗舰档**：`Huihui-Qwen3.8-27B-abliterated`（适配 A100 80GB 满血 BF16 / A100 40GB 8-bit / L4 24GB 4-bit）
    - 支持深度思考开关、流式进度展示，以及将对话生成的画面描述一键发往视觉提示词框。
- **开发者多用户隔离链接系统（`/admin`）**：
  - 支持一键生成独立邀请链接（`/?access=prism_xxxx`），自由控制每个链接的权限（可用模式、显卡档位、模型、自动开机、次数配额与有效期）及记录隔离模式（全新空白空间 / 可见默认空间历史），可选开启全站邀请门禁。
- **Google Colab 官方 API 自动弹性算力（`/admin`）**：
  - 直接对接官方 REST API `colaboratory.googleapis.com/v1beta`（`runtimespecs.list` / `runtimes.create` / `runtimes.list` / `runtimes.delete`）并通过 Jupyter WebSocket 远程引导无头 Worker。
  - **按需自动开机**：客户提交任务且当前无开机显卡时自动拉起 L4 / A100，实时在画布展示唤醒与模型加载进度。
  - **空闲自动关机**：后台看门狗可配置空闲自动销毁运行时（默认 15 分钟），防止忘记关机消耗计算单元。
  - **公网 PIN 码保护**：`/admin` 在公网访问时强制校验 6 位随机 `ADMIN_PIN`，防止未授权开关机。
- **多算力后端解耦架构**：
  - 统一采用 **`React 前端 ↔ FastAPI 调度中台 ↔ GPU Worker 反向轮询`** 架构，除 Colab 官方 API 与手动 Colab 笔记本外，还预留了 **Modal Serverless (`modal_backend/`)** 与 **GCP Cloud Run GPU (`cloudrun_gpu/`)** 引擎代码，可随时无缝切换商用弹性算力。

---

## 目录结构

```text
├── backend/                  # FastAPI 调度中台（SQLite 任务队列、Worker 心跳、Colab API 自动调度、媒体流分发）
│   ├── colab_api_manager.py  # Google Colab API v1beta 无头开关机、Jupyter 引导与空闲自动停机看门狗
│   ├── modal_bridge.py       # Modal Serverless GPU 桥接（备用）
│   └── main.py               # REST API + 单源托管前端静态资源
├── frontend/                 # React 19 + TypeScript + Tailwind v4 深色创作前端与 /admin 控制台
├── colab/                    # GPU Worker 推理引擎（支持无头 Drive API / HuggingFace 高速拉取与 8-bit 量化）
├── deploy/                   # Ubuntu + systemd + Nginx 一键部署脚本
├── scripts/                  # 本地构建、一键授权 Colab API、远程同步与演示启动脚本
├── modal_backend/            # Modal Serverless GPU 推理容器代码（备用）
└── cloudrun_gpu/             # Cloud Run L4 GPU 推理镜像代码（备用）
```

---

## 快速开始

### 1. 部署 24/7 调度中台（Linux 服务器，推荐 2C2G+）

在全新 Ubuntu 24.04 服务器上执行：

```bash
bash deploy/setup_hk_server.sh
```

脚本会自动安装 Python venv、注册 `prism-studio.service`（`127.0.0.1:8787`）并配置 Nginx 80 端口反代（支持大文件上传与视频 Range 流播放），同时自动生成 `studio_secrets.json`（含随机 `worker_token` 与 6 位 `admin_pin`）。

如果需要在 Windows 本机使用一键同步脚本：

1. 复制 `.prism-deploy.example.json` 为 `.prism-deploy.local.json`（已被 `.gitignore` 忽略，不会进入 Git），填入你的服务器 IP、SSH 用户名与私钥路径。
2. 运行 `同步更新到香港服务器.cmd`（或 `scripts/sync_to_hk.ps1`）即可自动编译前端并同步重启服务。

### 2. 配置 Google Colab 官方 API 自动开关机

1. 在 Google Cloud 控制台启用 **Colab API**（`colaboratory.googleapis.com`），创建一个 **桌面应用（Desktop app）** OAuth 2.0 客户端并下载 JSON 凭据文件。
2. 在本机运行：
   ```powershell
   python scripts/auth_colab_api.py
   ```
   或直接双击 `一键授权Colab_API.cmd`。脚本会在浏览器完成一次授权，实时校验你的可用 GPU（L4 / A100 / G4 / T4），并将凭证以 `600` 权限同步到服务器的 `/opt/prism-studio/runtime/data/colab_oauth.json`（绝不提交到仓库或云盘）。
3. 打开 `http://<YOUR_SERVER_IP>/admin`，输入 6 位 `ADMIN_PIN` 解锁即可一键管理开关机与空闲停机策略。

### 3. 本地开发预览（Windows）

- 双击 `仅本机启动工作站.cmd` 在 `http://127.0.0.1:8787` 启动本地中台与前端；
- 双击 `一键启动工作站(公网演示).cmd` 可自动拉起 Cloudflare Quick Tunnel 临时 HTTPS 公网链接。

---

## 安全与隐私说明

- 所有密钥与运行时凭据（`studio_secrets.json`、`colab_oauth.json`、`.prism-deploy.local.json`、`*.db`）均保存在运行目录外部或已加入 `.gitignore`，**请勿将真实凭据或服务器私钥提交到公开仓库**。
- 本项目仅供开源 AI 视觉创作与多组算力调度技术研究使用，请遵守所在地区法律法规及底层云平台服务条款。
