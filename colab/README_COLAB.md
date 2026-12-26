# Colab 开发者算力节点说明

本目录仅面向开发者调试或手动挂载 Colab GPU；如果已在 `/admin` 后台完成 **Google Colab 官方 API** OAuth 授权，则无需再手动打开笔记本，中台会自动无头开机、部署并空闲关机。

## 方式 A（推荐）：Google Colab 官方 API 全自动无头开关机
1. 在 Google Cloud 控制台启用 **Colab API**（`colaboratory.googleapis.com`）并创建一个桌面应用 OAuth 2.0 客户端，下载其 JSON 文件。
2. 在本机运行 `一键授权Colab_API.cmd`（或 `python scripts/auth_colab_api.py`），浏览器完成一次授权即可把刷新令牌加密部署到中台服务器。
3. 打开 `/admin` 输入 6 位 PIN 码解锁，即可一键开关 L4 / A100、配置空闲自动关机时间与允许客户端按需自动唤醒。

## 方式 B（备用）：手动运行 Colab 笔记本接入
1. 在开发者后台 `/admin` 展开「手动 Colab 笔记本调试接入」，获取 `CONTROL_PLANE_URL` 与 `WORKER_TOKEN`。
2. 在 Google Colab 打开 `colab/PrismStudio_Colab_Worker.ipynb`，菜单选择 **「运行时 → 更改运行时类型」**（推荐 L4 或 A100）。
3. 推荐在 Colab 左侧「Secrets」中新建 `PRISM_WORKER_TOKEN`，然后依次运行单元 1 与单元 2 即可自动上线。
