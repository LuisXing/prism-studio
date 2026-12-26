$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$CfgPath = Join-Path $ProjectRoot ".prism-deploy.local.json"
if (-not (Test-Path -LiteralPath $CfgPath)) {
  Write-Host "Missing .prism-deploy.local.json (copy from .prism-deploy.example.json and set host_ip)." -ForegroundColor Red
  exit 1
}

$cfg = Get-Content -Raw -Encoding UTF8 -LiteralPath $CfgPath | ConvertFrom-Json
$keyPath = $cfg.ssh_key -replace "^~", $HOME
$remote = "$($cfg.user)@$($cfg.host_ip)"

Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Prism Studio Server Credentials (SSH Live Read-Only)" -ForegroundColor White
Write-Host "  Target: $remote" -ForegroundColor Gray
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host ""

$raw = & ssh.exe -i $keyPath -o StrictHostKeyChecking=no -o ConnectTimeout=10 $remote "cat /opt/prism-studio/runtime/data/studio_secrets.json"
if ($LASTEXITCODE -ne 0) {
  Write-Host "SSH connection failed." -ForegroundColor Red
  exit 1
}

try {
  $sec = $raw | ConvertFrom-Json
  Write-Host ("  ADMIN_PIN    : " + $sec.admin_pin) -ForegroundColor Yellow
  Write-Host ("  WORKER_TOKEN : " + $sec.worker_token) -ForegroundColor Green
} catch {
  Write-Host $raw
}
Write-Host ""
