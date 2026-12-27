$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$CfgPath = Join-Path $ProjectRoot ".prism-deploy.local.json"
$TargetUrl = "http://127.0.0.1:8787/admin"

if (Test-Path -LiteralPath $CfgPath) {
  try {
    $cfg = Get-Content -Raw -Encoding UTF8 -LiteralPath $CfgPath | ConvertFrom-Json
    if ($cfg.host_ip -and $cfg.host_ip.Trim() -ne "") {
      $TargetUrl = "http://$($cfg.host_ip.Trim())/admin"
    }
  } catch {
    # Fallback to local URL if config cannot be parsed
  }
}

Write-Host "Opening Prism Studio Admin Console: $TargetUrl" -ForegroundColor Cyan
Start-Process $TargetUrl
