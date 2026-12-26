$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$VenvPy = Join-Path $env:LOCALAPPDATA "PrismStudioRuntime\venv\Scripts\python.exe"

if (-not (Test-Path -LiteralPath $VenvPy)) {
  throw "未找到运行环境，请先运行一次启动脚本初始化 venv。"
}

$env:PYTHONUTF8 = "1"
$env:PYTHONUNBUFFERED = "1"

$ModalToml = Join-Path $HOME ".modal.toml"
if (-not (Test-Path -LiteralPath $ModalToml)) {
  Write-Host "==> 检测到本机尚未登录 Modal，正在打开浏览器授权登录..." -ForegroundColor Cyan
  Write-Host "    请确保当前代理节点可以流畅打开 https://modal.com，并在浏览器中点击 Authorize。" -ForegroundColor Yellow
  & $VenvPy -u -m modal token new
  if ($LASTEXITCODE -ne 0) { throw "Modal 授权登录失败，请检查代理节点是否可访问 modal.com 后重试。" }
}

Write-Host "==> 正在部署 Prism Studio Modal Serverless GPU 应用 (prism-studio-gpu)..." -ForegroundColor Cyan
Push-Location $ProjectRoot
try {
  & $VenvPy -u -m modal deploy modal_backend\prism_modal_app.py
  if ($LASTEXITCODE -ne 0) { throw "modal deploy 失败" }
} finally {
  Pop-Location
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  Modal Serverless GPU 部署成功！(应用名: prism-studio-gpu)" -ForegroundColor Green
Write-Host "  下一步：打开 http://127.0.0.1:8787/admin" -ForegroundColor Yellow
Write-Host "  1. 点击「探测部署 & 同步云盘模型」" -ForegroundColor White
Write-Host "  2. 在下方模型仓库点击「CPU 极速拉取至 Modal 云盘」拉取 Qwen-Image-2.1 去审查版" -ForegroundColor White
Write-Host "============================================================" -ForegroundColor Green
