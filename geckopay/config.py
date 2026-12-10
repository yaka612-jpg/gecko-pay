"""Configuration loader for GeckoPay (reads .env and environment variables)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _parse_dotenv(dotenv_path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not dotenv_path.exists():
        return values
    for raw_line in dotenv_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key:
            values[key] = value
    return values


@dataclass(frozen=True)
class Settings:
    """Application runtime settings."""

    coingecko_api_key: str
    coingecko_api_tier: str
    solana_cluster: str
    solana_rpc_url: str
    solana_mainnet_rpc_url: str
    host: str
    port: int
    database_path: Path

    @property
    def coingecko_base_url(self) -> str:
        if self.coingecko_api_tier == "pro":
            return "https://pro-api.coingecko.com/api/v3"
        return "https://api.coingecko.com/api/v3"


def load_settings(env_path: Path | None = None) -> Settings:
    """Load settings from environment variables with .env fallback."""
    file_env = _parse_dotenv(env_path or (BASE_DIR / ".env"))

    def get(name: str, default: str = "") -> str:
        return os.environ.get(name, file_env.get(name, default)).strip()

    api_key = get("COINGECKO_API_KEY", "")
    tier = get("COINGECKO_API_TIER", "").lower()
    if not tier:
        tier = "demo" if api_key else "public"
    if tier not in {"public", "demo", "pro"}:
        tier = "public"

    db_raw = get("DATABASE_PATH", "data/geckopay.db")
    db_path = Path(db_raw)
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path

    cluster = get("SOLANA_CLUSTER", "devnet").lower()
    default_rpc = (
        "https://api.mainnet-beta.solana.com"
        if cluster == "mainnet-beta"
        else "https://api.devnet.solana.com"
    )
    rpc_url = get("SOLANA_RPC_URL", default_rpc)

    port_raw = get("PORT", "8787")
    try:
        port = int(port_raw)
    except ValueError:
        port = 8787

    default_host = (
        "0.0.0.0"
        if any(os.environ.get(k) for k in ("RENDER", "RAILWAY_ENVIRONMENT", "FLY_APP_NAME"))
        else "127.0.0.1"
    )

    return Settings(
        coingecko_api_key=api_key,
        coingecko_api_tier=tier,
        solana_cluster=cluster,
        solana_rpc_url=rpc_url,
        solana_mainnet_rpc_url=get(
            "SOLANA_MAINNET_RPC_URL", "https://api.mainnet-beta.solana.com"
        ),
        host=get("HOST", default_host),
        port=port,
        database_path=db_path,
    )
