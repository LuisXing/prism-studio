param(
  [switch]$ForceInstall
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$FrontendSrc = Join-Path $ProjectRoot "frontend"
$RuntimeRoot = Join-Path $env:LOCALAPPDATA "PrismStudioRuntime"
$BuildDir = Join-Path $RuntimeRoot "frontend-build"
$DistTarget = Join-Path $FrontendSrc "dist"

Write-Host "==> 同步前端源码至本机高速构建目录（避免 node_modules 拖慢 Google 云盘同步）" -ForegroundColor Cyan
New-Item -ItemType Directory -Force -Path $BuildDir | Out-Null

# Copy root config files
foreach ($file in @("package.json", "vite.config.ts", "tsconfig.json", "index.html")) {
  $srcPath = Join-Path $FrontendSrc $file
  if (Test-Path -LiteralPath $srcPath) {
    Copy-Item -LiteralPath $srcPath -Destination (Join-Path $BuildDir $file) -Force
  }
}

# Mirror src/ folder cleanly
$SrcFrom = Join-Path $FrontendSrc "src"
$SrcTo = Join-Path $BuildDir "src"
if (Test-Path -LiteralPath $SrcTo) {
  Remove-Item -LiteralPath $SrcTo -Recurse -Force
}
Copy-Item -LiteralPath $SrcFrom -Destination $SrcTo -Recurse -Force

Push-Location $BuildDir
try {
  $needInstall = $ForceInstall -or (-not (Test-Path -LiteralPath (Join-Path $BuildDir "node_modules")))
  if ($needInstall) {
    Write-Host "==> 安装前端依赖 (npm.cmd install)..." -ForegroundColor Cyan
    & npm.cmd install --no-audit --no-fund
    if ($LASTEXITCODE -ne 0) { throw "npm install 失败" }
  }

  Write-Host "==> 编译前端生产包 (npm.cmd run build)..." -ForegroundColor Cyan
  & npm.cmd run build
  if ($LASTEXITCODE -ne 0) { throw "前端构建失败" }
} finally {
  Pop-Location
}

Write-Host "==> 同步 dist/ 至工作站目录..." -ForegroundColor Cyan
if (Test-Path -LiteralPath $DistTarget) {
  Remove-Item -LiteralPath $DistTarget -Recurse -Force
}
Copy-Item -LiteralPath (Join-Path $BuildDir "dist") -Destination $DistTarget -Recurse -Force
Write-Host "前端构建完成：$DistTarget" -ForegroundColor Green
