# -*- coding: utf-8 -*-
"""One-click OAuth2 Desktop authorization for Official Google Colab API (colaboratory.googleapis.com/v1beta).

- Auto-locates downloaded `client_secret_*.json` (or accepts manual path).
- Runs a local loopback OAuth callback on http://127.0.0.1:<free_port>.
- Requests official Colab API + Drive readonly scopes.
- Live-verifies GET /v1beta/subscription & GET /v1beta/runtimespecs.
- Saves refresh token strictly to local AppData (never Google Drive) and securely uploads via SSH (chmod 600) to HK server.
"""
from __future__ import annotations

import glob
import http.server
import json
import os
import secrets
import socketserver
import subprocess
import sys
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

SCOPES = [
    "https://www.googleapis.com/auth/colaboratory",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/userinfo.email",
]

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"
COLAB_BASE = "https://colaboratory.googleapis.com/v1beta"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
LOCAL_DEPLOY_CFG = PROJECT_ROOT / ".prism-deploy.local.json"


def _load_deploy_target() -> tuple[str, str, Path]:
    host = os.environ.get("PRISM_SERVER_HOST", "").strip()
    user = os.environ.get("PRISM_SERVER_USER", "prism-studio-admin").strip()
    ssh_key = os.environ.get("PRISM_SSH_KEY", "").strip()
    if LOCAL_DEPLOY_CFG.exists():
        try:
            cfg = json.loads(LOCAL_DEPLOY_CFG.read_text(encoding="utf-8"))
            host = host or str(cfg.get("host_ip") or "").strip()
            user = str(cfg.get("user") or user).strip()
            ssh_key = ssh_key or str(cfg.get("ssh_key") or "").strip()
        except Exception:
            pass
    key_path = Path(os.path.expanduser(ssh_key)) if ssh_key else (Path.home() / ".ssh" / "prism_gcp_hk")
    return host, user, key_path


HK_HOST, HK_USER, HK_SSH_KEY = _load_deploy_target()
LOCAL_OUT_PATH = (
    Path(os.environ.get("LOCALAPPDATA", str(Path.home())))
    / "PrismStudioRuntime"
    / "data"
    / "colab_oauth.json"
)


def _find_client_secret_file(auto_pick: bool = False) -> Path:
    candidates: list[Path] = []
    for folder in (
        Path.home() / "Downloads",
        Path.home() / "Desktop",
        LOCAL_OUT_PATH.parent,
    ):
        if folder.exists():
            for p in glob.glob(str(folder / "client_secret*.json")):
                candidates.append(Path(p))
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)

    if candidates:
        if auto_pick:
            print(f"自动选用最新 OAuth 凭据文件：{candidates[0].name}")
            return candidates[0]
        print("检测到本机已下载的 Google OAuth 凭据文件：")
        for idx, p in enumerate(candidates[:5], 1):
            print(f"  [{idx}] {p}")
        choice = input("直接回车使用 [1]，或输入其他 JSON 文件路径：").strip().strip('"')
        if not choice:
            return candidates[0]
        if choice.isdigit() and 1 <= int(choice) <= len(candidates[:5]):
            return candidates[int(choice) - 1]
        p = Path(choice)
        if p.exists():
            return p
        raise FileNotFoundError(f"找不到文件：{p}")

    print("未在「下载」文件夹找到 client_secret_*.json。")
    print("请先在 GCP 控制台「凭据」页点击「Prism Studio Colab API」右侧的下载 JSON 图标，然后把文件拖到这里并回车：")
    manual = input("JSON 文件路径：").strip().strip('"')
    p = Path(manual)
    if not p.exists():
        raise FileNotFoundError(f"找不到文件：{p}")
    return p


def _load_client_config(path: Path) -> tuple[str, str]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    block = raw.get("installed") or raw.get("web") or raw
    cid = (block.get("client_id") or "").strip()
    csec = (block.get("client_secret") or "").strip()
    if not cid or not csec:
        raise ValueError("该 JSON 文件缺少 client_id 或 client_secret（请确认下载的是桌面应用 OAuth 凭据）")
    return cid, csec


def _run_loopback_oauth(client_id: str, client_secret: str) -> dict:
    state = secrets.token_urlsafe(16)
    result: dict[str, str | None] = {"code": None, "error": None}

    class CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            if qs.get("state", [""])[0] != state:
                result["error"] = "OAuth state mismatch"
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"State mismatch.")
                return
            if "error" in qs:
                result["error"] = qs["error"][0]
                self.send_response(400)
                self.end_headers()
                self.wfile.write(f"Authorization failed: {result['error']}".encode("utf-8"))
                return
            result["code"] = qs.get("code", [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(
                (
                    "<html><body style='font-family:sans-serif;background:#090c14;color:#e2e8f0;padding:40px'>"
                    "<h2>Prism Studio · Colab API 授权成功！</h2>"
                    "<p>你可以关闭此页面，回到命令行窗口查看自动同步结果。</p>"
                    "</body></html>"
                ).encode("utf-8")
            )

        def log_message(self, fmt, *args):
            pass

    with socketserver.TCPServer(("127.0.0.1", 0), CallbackHandler) as httpd:
        port = httpd.server_address[1]
        redirect_uri = f"http://127.0.0.1:{port}/callback"
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
        url = f"{AUTH_URL}?{urllib.parse.urlencode(params)}"
        print("\n正在打开浏览器完成 Google 授权（请选择你的 Google Colab 账号并点击继续/允许）...")
        print("若浏览器未自动弹出，请手动复制以下链接打开：\n", url, "\n")
        webbrowser.open(url)
        httpd.handle_request()

    if result["error"]:
        raise RuntimeError(f"授权取消或失败：{result['error']}")
    if not result["code"]:
        raise RuntimeError("未收到授权码 code")

    form = urllib.parse.urlencode(
        {
            "code": result["code"],
            "client_id": client_id,
            "client_secret": client_secret,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }
    ).encode("utf-8")
    req = urllib.request.Request(TOKEN_URL, data=form, method="POST")
    with urllib.request.urlopen(req, timeout=25) as resp:
        tok = json.loads(resp.read().decode("utf-8"))
    if not tok.get("refresh_token"):
        raise RuntimeError("Google 未返回 refresh_token（请重试并在授权页勾选全部权限）")
    return tok


def _get_json(url: str, access_token: str) -> dict:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {access_token}"})
    with urllib.request.urlopen(req, timeout=25) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    print("============================================================")
    print("  Prism Studio · Google Colab 官方 API 一键授权与云端同步")
    print("============================================================\n")

    auto_pick = "--auto" in sys.argv
    secret_file = _find_client_secret_file(auto_pick=auto_pick)
    client_id, client_secret = _load_client_config(secret_file)
    tok = _run_loopback_oauth(client_id, client_secret)
    access_token = tok["access_token"]

    email = ""
    try:
        email = _get_json(USERINFO_URL, access_token).get("email", "")
    except Exception:
        pass

    print(f"\n授权成功！账号：{email or '(已连接)'}")
    print("正在实测调用 Google Colab 官方 API v1beta 验证可用显卡...")
    try:
        sub = _get_json(f"{COLAB_BASE}/subscription", access_token)
        specs = _get_json(f"{COLAB_BASE}/runtimespecs", access_token).get("runtimeSpecs") or []
        eligible_gpus = sorted(
            {
                f"{s['key']['accelerator']} ({s['key']['shape']})"
                for s in specs
                if s.get("eligible") and (s.get("key") or {}).get("variant") == "VARIANT_GPU"
            }
        )
        print("  订阅等级：", sub.get("tier"))
        print("  可用 GPU：", ", ".join(eligible_gpus) if eligible_gpus else "无可用 GPU")
    except Exception as exc:
        print(f"  [提示] 实测 Colab API 返回警告：{exc}")

    creds_payload = {
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": tok["refresh_token"],
        "account_email": email,
        "scopes": SCOPES,
    }
    LOCAL_OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOCAL_OUT_PATH.write_text(json.dumps(creds_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已安全保存本机副本（不进入 Google 云盘）：{LOCAL_OUT_PATH}")

    if HK_HOST and HK_HOST != "YOUR_SERVER_IP" and HK_SSH_KEY.exists():
        print(f"正在通过 SSH 加密上传到远程服务器 ({HK_HOST}) 并触发自动同步...")
        ssh_opts = ["-i", str(HK_SSH_KEY), "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=15"]
        remote_tmp = "/tmp/prism_colab_oauth.json"
        subprocess.check_call(
            ["scp.exe", *ssh_opts, str(LOCAL_OUT_PATH), f"{HK_USER}@{HK_HOST}:{remote_tmp}"]
        )
        remote_cmd = (
            "mkdir -p /opt/prism-studio/runtime/data && "
            f"mv {remote_tmp} /opt/prism-studio/runtime/data/colab_oauth.json && "
            "chmod 600 /opt/prism-studio/runtime/data/colab_oauth.json && "
            "sudo systemctl restart prism-studio && sleep 3 && "
            "curl -sS http://127.0.0.1/api/health && echo"
        )
        subprocess.check_call(["ssh.exe", *ssh_opts, f"{HK_USER}@{HK_HOST}", remote_cmd])
        print(f"\n全部完成！请打开 http://{HK_HOST}/admin 点击「刷新显卡与实例状态」即可一键开关机！")
    else:
        print(f"[提示] 未配置远程服务器或 SSH 密钥（见 .prism-deploy.example.json），仅保存了本机授权文件：{LOCAL_OUT_PATH}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"\n[错误] {e}")
        sys.exit(1)
