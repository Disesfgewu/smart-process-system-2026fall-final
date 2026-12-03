"""系統設定讀取模組（金鑰優先從 .env 讀取，不將任何金鑰輸出至回應或日誌）。"""

import os
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = PROJECT_ROOT / ".env"

_DOTENV_PRIORITY_KEYS: tuple[tuple[str, str], ...] = (
    ("anthropic_api_key", "ANTHROPIC_API_KEY"),
    ("nvidia_api_key", "NVIDIA_API_KEY"),
    ("google_api_key", "GOOGLE_API_KEY"),
    ("embedding_api", "EMBEDDING_API"),
    ("app_encryption_key", "APP_ENCRYPTION_KEY"),
)


def _read_dotenv_map() -> dict[str, str]:
    """讀取專案根目錄 .env 的鍵值對（去除前後引號與空白）。"""
    if not ENV_FILE.is_file():
        return {}
    out: dict[str, str] = {}
    for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        clean_v = v.strip()
        if len(clean_v) >= 2 and clean_v[0] == clean_v[-1] and clean_v[0] in {"'", '"'}:
            clean_v = clean_v[1:-1].strip()
        out[k.strip()] = clean_v
    return out


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(ENV_FILE),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = Field(default="")
    app_encryption_key: str = Field(default="")

    anthropic_api_key: str = Field(default="")
    nvidia_api_key: str = Field(default="")
    google_api_key: str = Field(default="")

    embedding_url: str = Field(default="https://integrate.api.nvidia.com/v1")
    embedding_model: str = Field(default="nvidia/nemotron-3.5-embed-1b")
    embedding_api: str = Field(default="")

    ollama_base_url: str = Field(default="http://127.0.0.1:11434")
    ollama_default_model: str = Field(default="qwen2.5:3b")

    backend_host: str = Field(default="127.0.0.1")
    backend_port: int = Field(default=28401)
    frontend_port: int = Field(default=28402)
    data_dir: str = Field(default="data")
    log_dir: str = Field(default="logs")
    hf_token: str = Field(default="")

    def model_post_init(self, __context: object) -> None:
        """API 與主加密金鑰優先採用專案 .env，避免被 shell 環境變數靜默覆蓋（SPEC 3.2）。"""
        dotenv_map = _read_dotenv_map()
        for attr, env_key in _DOTENV_PRIORITY_KEYS:
            val = dotenv_map.get(env_key, "")
            if val:
                object.__setattr__(self, attr, val)

    @property
    def data_path(self) -> Path:
        p = Path(self.data_dir)
        return p if p.is_absolute() else (PROJECT_ROOT / p)

    @property
    def log_path(self) -> Path:
        p = Path(self.log_dir)
        return p if p.is_absolute() else (PROJECT_ROOT / p)

    def secret_values(self) -> list[str]:
        """僅供日誌遮罩使用，回傳長度足夠的非空密鑰與資料庫密碼字串清單。"""
        db_pass = ""
        try:
            parsed = urlparse(self.database_url)
            if parsed.password:
                db_pass = parsed.password
        except Exception:
            pass
        candidates = [
            self.app_encryption_key,
            self.anthropic_api_key,
            self.nvidia_api_key,
            self.google_api_key,
            self.embedding_api,
            os.environ.get("NVIDIA_API_KEY", ""),
            self.hf_token,
            db_pass,
        ]
        return [val.strip() for val in candidates if val and len(val.strip()) >= 8]

    def safe_config_summary(self) -> dict[str, object]:
        """回傳不含任何金鑰與密碼的安全設定摘要。"""
        db_safe = self.database_url.split("@")[-1] if "@" in self.database_url else "configured"
        return {
            "backend_host": self.backend_host,
            "backend_port": self.backend_port,
            "frontend_port": self.frontend_port,
            "database_target": db_safe,
            "data_dir": str(self.data_dir),
            "log_dir": str(self.log_dir),
            "ollama_base_url": self.ollama_base_url,
            "ollama_default_model": self.ollama_default_model,
            "embedding_url": self.embedding_url,
            "embedding_model": self.embedding_model,
            "app_encryption_key_configured": bool(self.app_encryption_key.strip()),
            "anthropic_env_configured": bool(self.anthropic_api_key.strip()),
            "nvidia_env_configured": bool(self.nvidia_api_key.strip()),
            "google_env_configured": bool(self.google_api_key.strip()),
            "embedding_api_configured": bool((self.embedding_api or self.nvidia_api_key).strip()),
        }


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
