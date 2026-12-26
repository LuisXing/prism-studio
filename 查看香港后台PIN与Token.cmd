@echo off
chcp 65001 >nul
echo === Prism Studio 远程服务器运维凭据 (实时通过 SSH 读取，不落盘明文) ===
powershell -NoProfile -ExecutionPolicy Bypass -Command "$cfgPath = Join-Path '%~dp0' '.prism-deploy.local.json'; if (!(Test-Path $cfgPath)) { Write-Error '请先复制 .prism-deploy.example.json 为 .prism-deploy.local.json 并填入服务器 IP'; exit 1 }; $c = Get-Content -Raw $cfgPath | ConvertFrom-Json; $k = ($c.ssh_key -replace '^~', $HOME); ssh -i $k -o StrictHostKeyChecking=no ($c.user + '@' + $c.host_ip) 'cat /opt/prism-studio/runtime/data/studio_secrets.json; echo'"
pause
