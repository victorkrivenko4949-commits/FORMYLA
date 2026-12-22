"""Direct DeepSeek API settings shared by drawing, solution and photo requests."""
import os

CHAT_URL = "https://api.deepseek.com/v1/chat/completions"
FLASH = "deepseek-v4-flash"
PRO = "deepseek-v4-pro"


def api_key() -> str:
    return os.getenv("DEEPSEEK_API_KEY", "").strip()


def model_from_env(name: str, default: str) -> str:
    """Ignore stale model IDs from deployments that previously used other providers."""
    model = os.getenv(name, "").strip()
    return model if model.startswith("deepseek-") else default
