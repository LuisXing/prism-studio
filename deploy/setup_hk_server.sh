#!/usr/bin/env bash
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
export NEEDRESTART_MODE=l

APP_DIR="/opt/prism-studio"
DATA_DIR="/opt/prism-studio/runtime"
PORT="8787"

echo "==> [1/5] Installing system packages (python3-venv, nginx, curl)..."
sudo -E apt-get update -qq
sudo -E apt-get install -y -qq -o Dpkg::Options::="--force-confold" python3 python3-venv python3-pip nginx curl

echo "==> [2/5] Preparing runtime directories..."
sudo mkdir -p "$APP_DIR" "$DATA_DIR/data" "$DATA_DIR/AI_outputs/prism_studio/outputs" "$DATA_DIR/AI_outputs/prism_studio/uploads"
sudo chown -R "$USER:$USER" "$APP_DIR"

echo "==> [3/5] Setting up Python virtual environment..."
if [ ! -d "$DATA_DIR/venv" ]; then
  python3 -m venv "$DATA_DIR/venv"
fi
"$DATA_DIR/venv/bin/pip" install -q -U pip
"$DATA_DIR/venv/bin/pip" install -q -r "$APP_DIR/backend/requirements.txt"

echo "==> [4/5] Configuring systemd service (prism-studio)..."
PUBLIC_IP="$(curl -sS -m 5 -H "Metadata-Flavor: Google" http://metadata.google.internal/computeMetadata/v1/instance/network-interfaces/0/access-configs/0/external-ip || curl -sS -m 5 https://api.ipify.org || echo "")"
if [ -n "$PUBLIC_IP" ]; then
  echo "http://$PUBLIC_IP" > "$APP_DIR/public-link.txt"
fi

sudo tee /etc/systemd/system/prism-studio.service >/dev/null <<EOF
[Unit]
Description=Prism Studio Control Plane & Frontend
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$APP_DIR
Environment="PYTHONUTF8=1"
Environment="PRISM_PORT=$PORT"
Environment="PRISM_RUNTIME_DIR=$DATA_DIR"
Environment="PRISM_DRIVE_ROOT=$DATA_DIR"
ExecStart=$DATA_DIR/venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port $PORT
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable prism-studio
sudo systemctl restart prism-studio

echo "==> [5/5] Configuring Nginx reverse proxy on port 80 (supports 100MB media uploads & streaming)..."
sudo tee /etc/nginx/sites-available/prism-studio >/dev/null <<EOF
server {
    listen 80 default_server;
    listen [::]:80 default_server;
    server_name _;
    client_max_body_size 150M;

    location / {
        proxy_pass http://127.0.0.1:$PORT;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_read_timeout 600s;
        proxy_send_timeout 600s;
        proxy_buffering off;
    }
}
EOF
sudo rm -f /etc/nginx/sites-enabled/default
sudo ln -sf /etc/nginx/sites-available/prism-studio /etc/nginx/sites-enabled/prism-studio
sudo nginx -t
sudo systemctl disable --now caddy >/dev/null 2>&1 || true
sudo systemctl enable nginx
sudo systemctl restart nginx

sleep 2
echo "==> Verifying local health..."
curl -sS "http://127.0.0.1:$PORT/api/health"
echo ""
echo "==> Verifying port 80 health..."
curl -sS "http://127.0.0.1/api/health"
echo ""
echo "==> Done! Client URL: http://${PUBLIC_IP:-<YOUR_IP>}  |  Admin Console: http://${PUBLIC_IP:-<YOUR_IP>}/admin"
