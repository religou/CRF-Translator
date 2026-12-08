"""应用配置：从环境变量和 .env 读取，环境变量优先。"""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    openai_base_url: str
    openai_api_key: SecretStr
    openai_model: str
    openai_reasoning_effort: str = "none"
    translate_qps: int = 4
    max_pages_per_part: int = 50
    # BabelDOC 默认跳过少于 5 个字符的文本，CRF 里 Sex、Unit、Yes 这类短字段名会因此不翻译。
    min_text_length: int = 1
    max_upload_mb: int = 500
    file_retention_days: int = 30
    data_dir: Path = Path("./data")


@lru_cache
def get_settings() -> AppSettings:
    return AppSettings()
