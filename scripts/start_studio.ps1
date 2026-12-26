param(
  [int]$Port = 8787,
  [switch]$LocalOnly,
  [switch]$NoWait,
  [switch]$OpenBrowser
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$RuntimeRoot = Join-Path $env:LOCALAPPDATA "PrismStudioRuntime"
$VenvDir = Join-Path $RuntimeRoot "venv"
$LogDir = Join-Path $RuntimeRoot "logs"
$DataDir = Join-Path $RuntimeRoot "data"
$BackendOutLog = Join-Path $LogDir "backend.out.log"
$BackendErrLog = Join-Path $LogDir "backend.err.log"
$TunnelOutLog = Join-Path $LogDir "cloudflared.out.log"
$TunnelErrLog = Join-Path $LogDir "cloudflared.err.log"
$LinkPath = Join-Path $ProjectRoot "public-link.txt"
$DistIndex = Join-Path $ProjectRoot "frontend\dist\index.html"

New-Item -ItemType Directory -Force -Path $RuntimeRoot, $LogDir, $DataDir | Out-Null

function Resolve-Python313 {
  $preferred = Join-Path $env:LOCALAPPDATA "Programs\Python\Python313\python.exe"
  if (Test-Path -LiteralPath $preferred) { return $preferred }
  $cmd = Get-Command python -ErrorAction SilentlyContinue
  if ($cmd) { return $cmd.Source }
  throw "未找到 Python 3.13，请确认本机 Python 安装路径。"
}

function Resolve-Cloudflared {
  $sys = "C:\Program Files (x86)\cloudflared\cloudflared.exe"
  if (Test-Path -LiteralPath $sys) { return $sys }
  $inPath = Get-Command cloudflared -ErrorAction SilentlyContinue
  if ($inPath) { return $inPath.Source }
  $localBin = Join-Path $RuntimeRoot "cloudflared.exe"
  if (-not (Test-Path -LiteralPath $localBin)) {
    Write-Host "==> 下载 cloudflared.exe 至本地运行目录..." -ForegroundColor Cyan
    Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe" -OutFile $localBin
  }
  return $localBin
}

function Test-LocalHealth {
  param([string]$Url)
  try {
    # Bypass Clash / system HTTP proxy for 127.0.0.1 health checks
    $out = & curl.exe --noproxy "*" -sS -m 3 -o NUL -w "%{http_code}" $Url 2>$null
    return ($out -eq "200")
  } catch {
    return $false
  }
}

function Read-TunnelUrl {
  $text = ""
  if (Test-Path -LiteralPath $TunnelOutLog) { $text += Get-Content -Raw -LiteralPath $TunnelOutLog -ErrorAction SilentlyContinue }
  if (Test-Path -LiteralPath $TunnelErrLog) { $text += "`n" + (Get-Content -Raw -LiteralPath $TunnelErrLog -ErrorAction SilentlyContinue) }
  if ($text -match "https://[a-zA-Z0-9-]+\.trycloudflare\.com") {
    return $Matches[0]
  }
  return $null
}

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Prism Studio · 自媒体 AI 视觉工作站 一键启动器" -ForegroundColor White
Write-Host "============================================================" -ForegroundColor Cyan

# 1. Ensure local SSD Python venv (never creates .venv inside Google Drive)
$VenvPython = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path -LiteralPath $VenvPython)) {
  $BasePy = Resolve-Python313
  Write-Host "==> 初始化本机 Python 运行环境 ($VenvDir)..." -ForegroundColor Cyan
  & $BasePy -m venv $VenvDir
  if ($LASTEXITCODE -ne 0) { throw "创建 Python 虚拟环境失败" }
}

$CheckImport = & $VenvPython -c "import fastapi, uvicorn, PIL, httpx, multipart" 2>&1
if ($LASTEXITCODE -ne 0) {
  Write-Host "==> 安装调度中台后端依赖..." -ForegroundColor Cyan
  & $VenvPython -m pip install -q -r (Join-Path $ProjectRoot "backend\requirements.txt")
  if ($LASTEXITCODE -ne 0) { throw "安装后端依赖失败" }
}

# 2. Ensure frontend dist exists
if (-not (Test-Path -LiteralPath $DistIndex)) {
  Write-Host "==> 首次启动未检测到前端编译包，正在自动构建..." -ForegroundColor Cyan
  & powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "build_frontend.ps1")
  if ($LASTEXITCODE -ne 0) { throw "前端自动构建失败" }
}

# 3. Start Control Plane backend if not already healthy
$LocalBase = "http://127.0.0.1:$Port"
$HealthUrl = "$LocalBase/api/health"
$BackendProc = $null

if (-not (Test-LocalHealth -Url $HealthUrl)) {
  Write-Host "==> 启动 Prism Studio 调度中台 ($LocalBase)..." -ForegroundColor Cyan
  Remove-Item -LiteralPath $BackendOutLog, $BackendErrLog -Force -ErrorAction SilentlyContinue
  $env:PYTHONUTF8 = "1"
  $env:PRISM_PORT = "$Port"
  $BackendProc = Start-Process -FilePath $VenvPython `
    -ArgumentList @("-m", "uvicorn", "backend.main:app", "--host", "127.0.0.1", "--port", "$Port") `
    -WorkingDirectory $ProjectRoot `
    -RedirectStandardOutput $BackendOutLog `
    -RedirectStandardError $BackendErrLog `
    -WindowStyle Hidden `
    -PassThru

  $ok = $false
  for ($i = 0; $i -lt 45; $i++) {
    Start-Sleep -Milliseconds 500
    if (Test-LocalHealth -Url $HealthUrl) { $ok = $true; break }
    if ($BackendProc.HasExited) { break }
  }
  if (-not $ok) {
    Write-Host "后端启动失败，错误日志如下：" -ForegroundColor Red
    if (Test-Path -LiteralPath $BackendErrLog) { Get-Content -Tail 40 -LiteralPath $BackendErrLog }
    throw "调度中台未能通过健康检查：$HealthUrl"
  }
  Write-Host "调度中台运行正常：$LocalBase" -ForegroundColor Green
} else {
  Write-Host "检测到已有中台在运行：$LocalBase" -ForegroundColor Yellow
}

# Read local admin PIN for display
$AdminPin = ""
$SecretsFile = Join-Path $DataDir "studio_secrets.json"
if (Test-Path -LiteralPath $SecretsFile) {
  try {
    $sec = Get-Content -Raw -LiteralPath $SecretsFile | ConvertFrom-Json
    $AdminPin = $sec.admin_pin
  } catch {}
}

$TunnelProc = $null
$PublicUrl = $null

if (-not $LocalOnly) {
  $Cloudflared = Resolve-Cloudflared
  Write-Host "==> 启动 Cloudflare Quick Tunnel 公网 HTTPS 隧道..." -ForegroundColor Cyan

  for ($attempt = 1; $attempt -le 3 -and -not $PublicUrl; $attempt++) {
    Remove-Item -LiteralPath $TunnelOutLog, $TunnelErrLog -Force -ErrorAction SilentlyContinue
    if ($attempt -gt 1) {
      Write-Host "    第 $attempt 次重试申请 Cloudflare 临时公网域名..." -ForegroundColor Yellow
      Start-Sleep -Seconds 5
    }

    $TunnelProc = Start-Process -FilePath $Cloudflared `
      -ArgumentList @("tunnel", "--url", $LocalBase, "--protocol", "http2", "--no-autoupdate") `
      -WorkingDirectory $ProjectRoot `
      -RedirectStandardOutput $TunnelOutLog `
      -RedirectStandardError $TunnelErrLog `
      -WindowStyle Hidden `
      -PassThru

    for ($i = 0; $i -lt 25 -and -not $PublicUrl; $i++) {
      Start-Sleep -Seconds 1
      $PublicUrl = Read-TunnelUrl
      if ($TunnelProc.HasExited) { break }
    }

    if (-not $PublicUrl -and $TunnelProc -and -not $TunnelProc.HasExited) {
      Stop-Process -Id $TunnelProc.Id -Force -ErrorAction SilentlyContinue
    }
  }

  if ($PublicUrl) {
    Set-Content -LiteralPath $LinkPath -Value $PublicUrl -Encoding ascii
    try { Set-Clipboard -Value $PublicUrl } catch {}
  } else {
    $errTail = ""
    if (Test-Path -LiteralPath $TunnelErrLog) { $errTail = Get-Content -Raw -LiteralPath $TunnelErrLog -ErrorAction SilentlyContinue }
    Write-Host ""
    Write-Host "警告：未能申请到 trycloudflare.com 临时公网域名（本机工作站仍正常运行）。" -ForegroundColor Yellow
    if ($errTail -match "429") {
      Write-Host "原因：Cloudflare 对当前代理出口 IP 返回了 429 临时频控。切换一个代理节点，或 1 分钟后重新运行即可恢复。" -ForegroundColor Yellow
    } else {
      Write-Host "详情请查看日志：$TunnelErrLog" -ForegroundColor Yellow
    }
  }
}

Write-Host ""
Write-Host "============================================================" -ForegroundColor Green
Write-Host "  Prism Studio 已就绪！" -ForegroundColor Green
Write-Host "  客户端工作站   : $LocalBase" -ForegroundColor White
Write-Host "  开发者运维后台 : $LocalBase/admin  (仅内部管理，客户端不可见)" -ForegroundColor Magenta
if ($PublicUrl) {
  Write-Host "  客户公网网址   : $PublicUrl" -ForegroundColor Yellow
  Write-Host "  后台公网网址   : $PublicUrl/admin" -ForegroundColor Cyan
  Write-Host "  (公网链接已自动复制到剪贴板，并保存到 public-link.txt)" -ForegroundColor Gray
}
if ($AdminPin) {
  Write-Host "  开发者解锁 PIN : $AdminPin (公网打开 /admin 时需要，本机免密)" -ForegroundColor Cyan
}
Write-Host "  云端作品目录   : AI_outputs\prism_studio" -ForegroundColor Gray
Write-Host "============================================================" -ForegroundColor Green
Write-Host ""
Write-Host "下一步接入 Colab 真显卡：" -ForegroundColor Cyan
Write-Host "  1. 打开开发者后台 $LocalBase/admin -> 一键复制 3 行 Colab 接入配置" -ForegroundColor White
Write-Host "  2. 在 Google Colab 打开 MyDrive/Colab Notebooks/PrismStudio_Colab_Worker.ipynb 并运行" -ForegroundColor White
Write-Host ""

if ($OpenBrowser) {
  Start-Process $LocalBase | Out-Null
}

if ($NoWait) {
  return
}

Write-Host "保持本窗口打开以维持公网访问与 Colab 通信。按回车键 (Enter) 安全关闭服务..." -ForegroundColor Yellow
Read-Host | Out-Null

if ($TunnelProc -and -not $TunnelProc.HasExited) {
  Stop-Process -Id $TunnelProc.Id -Force -ErrorAction SilentlyContinue
}
if ($BackendProc -and -not $BackendProc.HasExited) {
  Stop-Process -Id $BackendProc.Id -Force -ErrorAction SilentlyContinue
}
Write-Host "服务已停止。" -ForegroundColor Gray
