param(
  [string]$HostIp = "",
  [string]$User = "",
  [string]$SshKey = "",
  [switch]$SkipBuild
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$LocalCfgPath = Join-Path $ProjectRoot ".prism-deploy.local.json"
if (Test-Path -LiteralPath $LocalCfgPath) {
  $cfg = Get-Content -Raw -Encoding UTF8 -LiteralPath $LocalCfgPath | ConvertFrom-Json
  if (-not $HostIp -and $cfg.host_ip) { $HostIp = $cfg.host_ip }
  if (-not $User -and $cfg.user) { $User = $cfg.user }
  if (-not $SshKey -and $cfg.ssh_key) { $SshKey = $cfg.ssh_key }
}
if (-not $HostIp) { $HostIp = $env:PRISM_SERVER_HOST }
if (-not $User) { $User = if ($env:PRISM_SERVER_USER) { $env:PRISM_SERVER_USER } else { "prism-studio-admin" } }
if (-not $SshKey) { $SshKey = if ($env:PRISM_SSH_KEY) { $env:PRISM_SSH_KEY } else { "~/.ssh/prism_gcp_hk" } }
if (-not $HostIp -or $HostIp -eq "YOUR_SERVER_IP") {
  throw "请先复制 .prism-deploy.example.json 为 .prism-deploy.local.json 并填入你的服务器 IP，或传入 -HostIp 参数。"
}

$KeyPath = $SshKey -replace "^~", $HOME
$Remote = "${User}@${HostIp}"
$Bundle = Join-Path $env:TEMP "prism-studio-sync.tar.gz"
$sshOpts = @("-i", $KeyPath, "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=15")

if (-not $SkipBuild) {
  Write-Host "==> 1. 编译最新前端生产包..." -ForegroundColor Cyan
  & powershell -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot "build_frontend.ps1")
  if ($LASTEXITCODE -ne 0) { throw "前端构建失败" }
}

Write-Host "==> 2. 打包并上传至香港服务器 ($HostIp)..." -ForegroundColor Cyan
Push-Location $ProjectRoot
try {
  if (Test-Path -LiteralPath $Bundle) { Remove-Item -LiteralPath $Bundle -Force }
  & tar.exe -czf $Bundle backend frontend/dist colab modal_backend deploy/setup_hk_server.sh
  if ($LASTEXITCODE -ne 0) { throw "打包失败" }
} finally {
  Pop-Location
}

& scp.exe @sshOpts $Bundle "${Remote}:/tmp/prism-studio-sync.tar.gz"
if ($LASTEXITCODE -ne 0) { throw "scp 上传失败" }

Write-Host "==> 3. 解压更新并平滑重启 prism-studio 服务..." -ForegroundColor Cyan
& ssh.exe @sshOpts $Remote 'tar -xzf /tmp/prism-studio-sync.tar.gz -C /opt/prism-studio && rm -f /tmp/prism-studio-sync.tar.gz && sudo systemctl restart prism-studio && sleep 2 && curl -sS http://127.0.0.1/api/health && echo'
if ($LASTEXITCODE -ne 0) { throw "远程重启失败" }

Remove-Item -LiteralPath $Bundle -Force -ErrorAction SilentlyContinue
Write-Host ""
Write-Host "香港服务器同步更新成功！公网访问：http://$HostIp  |  管理后台：http://$HostIp/admin" -ForegroundColor Green
