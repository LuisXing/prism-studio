from __future__ import annotations

import json
import os
import secrets
from pathlib import Path

WORKSPACE_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIST_DIR = WORKSPACE_ROOT / "frontend" / "dist"
PUBLIC_LINK_FILE = WORKSPACE_ROOT / "public-link.txt"

# Keep volatile SQLite WAL / runtime secrets on fast local SSD rather than DriveFS
LOCAL_RUNTIME_ROOT = Path(
    os.environ.get(
        "PRISM_RUNTIME_DIR",
        str(Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "PrismStudioRuntime"),
    )
)
RUNTIME_DATA_DIR = LOCAL_RUNTIME_ROOT / "data"
RUNTIME_DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = RUNTIME_DATA_DIR / "prism_studio.db"
SECRETS_PATH = RUNTIME_DATA_DIR / "studio_secrets.json"

# Optional local Google Drive for Desktop mount (set PRISM_DRIVE_ROOT to customize)
def _resolve_default_drive_root() -> Path:
    env_root = os.environ.get("PRISM_DRIVE_ROOT", "").strip()
    if env_root:
        return Path(env_root)
    for candidate in (Path(r"G:\My Drive"), Path(r"G:\我的云端硬盘")):
        if candidate.exists():
            return candidate
    return RUNTIME_DATA_DIR / "drive_storage"


DRIVE_ROOT = _resolve_default_drive_root()
DRIVE_AVAILABLE = DRIVE_ROOT.exists() and DRIVE_ROOT != (RUNTIME_DATA_DIR / "drive_storage")

# Drive asset directories (strictly non-destructive: uses a dedicated subfolder for studio)
if DRIVE_AVAILABLE:
    DRIVE_MODELS_ROOT = DRIVE_ROOT / "AI_models" / "weights"
    DRIVE_MARKERS_ROOT = DRIVE_ROOT / "AI_models" / "markers"
    DRIVE_LEGACY_OUTPUTS_ROOT = DRIVE_ROOT / "AI_outputs"
    STUDIO_STORAGE_ROOT = DRIVE_ROOT / "AI_outputs" / "prism_studio"
else:
    DRIVE_MODELS_ROOT = RUNTIME_DATA_DIR / "AI_models" / "weights"
    DRIVE_MARKERS_ROOT = RUNTIME_DATA_DIR / "AI_models" / "markers"
    DRIVE_LEGACY_OUTPUTS_ROOT = RUNTIME_DATA_DIR / "AI_outputs"
    STUDIO_STORAGE_ROOT = RUNTIME_DATA_DIR / "AI_outputs" / "prism_studio"

STUDIO_OUTPUTS_DIR = STUDIO_STORAGE_ROOT / "outputs"
STUDIO_UPLOADS_DIR = STUDIO_STORAGE_ROOT / "uploads"

for _d in (STUDIO_OUTPUTS_DIR, STUDIO_UPLOADS_DIR):
    try:
        _d.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass

DRIVE_ACCOUNT_EMAIL = os.environ.get("PRISM_DRIVE_ACCOUNT", "your-google-account@gmail.com")
SERVER_PORT = int(os.environ.get("PRISM_PORT", "8787"))
# Workers run a dedicated 10s background heartbeat thread even during 30GB downloads & GPU inference
WORKER_HEARTBEAT_TIMEOUT_SEC = int(os.environ.get("PRISM_WORKER_TIMEOUT", "120"))


def load_or_create_secrets() -> dict[str, str]:
    """Store local worker/admin tokens outside Google Drive so secrets never sync to cloud."""
    if SECRETS_PATH.exists():
        try:
            data = json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
            if data.get("worker_token") and data.get("admin_pin"):
                return data
        except Exception:
            pass
    data = {
        "worker_token": os.environ.get("PRISM_WORKER_TOKEN") or f"prism_wk_{secrets.token_urlsafe(24)}",
        "admin_pin": os.environ.get("PRISM_ADMIN_PIN") or secrets.token_hex(3).upper(),
    }
    SECRETS_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data


SECRETS = load_or_create_secrets()
WORKER_TOKEN = os.environ.get("PRISM_WORKER_TOKEN") or SECRETS["worker_token"]
ADMIN_PIN = os.environ.get("PRISM_ADMIN_PIN") or SECRETS["admin_pin"]


def get_public_url() -> str | None:
    if PUBLIC_LINK_FILE.exists():
        try:
            val = PUBLIC_LINK_FILE.read_text(encoding="utf-8").strip()
            if val.startswith("http"):
                return val
        except Exception:
            pass
    return None
