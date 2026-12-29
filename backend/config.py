"""应用配置：从环境变量和 .env 读取，环境变量优先。"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    openai_base_url: str
    openai_api_key: SecretStr
    openai_model: str
    openai_reasoning_effort: str = "none"
    # 公司网关偶发单个请求卡住几十秒甚至更久；openai SDK 默认超时 600 秒，
    # 设成 60 秒后超时请求会被 SDK 自动重试（默认 2 次），不再拖住整段翻译。
    openai_timeout: float = 60
    # 实测网关 16 并发无 429；并发越高越能掩盖偶发的慢请求。
    translate_qps: int = 16
    # 翻译方式（ADR 0007）：term 按术语翻译（术语抽取 + 术语库 + 翻译接口，不用大模型）；
    # llm 为原来的方式（BabelDOC 按文本块交给大模型，并自动抽取术语）。新方式稳定后删除 llm。
    translate_mode: Literal["term", "llm"] = "term"
    # 公司的翻译接口（按术语翻译时，给术语库里查不到的项提供译法）。账号只放在 .env 或环境变量里。
    hr_translate_base_url: str = "https://ai-translate.hengrui.com/admin-api/system"
    hr_translate_username: str = ""
    hr_translate_password: SecretStr = SecretStr("")
    hr_translate_captcha_verification: SecretStr = SecretStr("")
    hr_translate_is_cache: bool = True
    hr_translate_scene: int = 3
    hr_translate_type: int = 1
    hr_translate_source: str = "BEeMI2LBTA"
    hr_translate_timeout: float = 30
    # 同时进行的翻译接口请求数
    hr_translate_concurrency: int = 16
    max_pages_per_part: int = 50
    # BabelDOC 默认跳过少于 5 个字符的文本，CRF 里 Sex、Unit、Yes 这类短字段名会因此不翻译。
    min_text_length: int = 1
    # 译文放不下原文框时先保持字号扩框（不越过表格线），仍放不下才缩小字号。
    # BabelDOC 原本先缩字号，表格里的短标签会变得很小。需要恒瑞 BabelDOC fork（ADR 0002）。
    babeldoc_expand_before_shrink: bool = True
    # 版面模型没给表格单元格文本框时，BabelDOC 把单元格里的每一行当成一段单独翻译，
    # 窄列表头（如折成 Star/t/Dat/e 的 Start Date）会译不全。打开后同一单元格的行合成一段。
    babeldoc_merge_cell_lines: bool = True
    # 术语匹配时再去掉空白匹配一次，单元格合并后被拆开的词（Star t Dat e）也能命中术语库。
    babeldoc_glossary_ignore_whitespace: bool = True
    # 开启自动抽取术语时，BabelDOC 原本只用自动抽取的术语翻译，术语快照不生效。
    # 打开后术语快照照常生效，原文相同时优先于自动抽取的术语（ADR 0003）。
    babeldoc_keep_glossaries_with_auto_extract: bool = True
    # 页眉页脚里的版本号、页码和页眉上的项目方案编号（页面标记）保持原样：不翻译、不重新排版、不抽取为术语。
    babeldoc_keep_page_marks: bool = True
    max_upload_mb: int = 500
    # 页面底部显示的版本号
    app_version: str = "CRF Translation V0.0.1"
    file_retention_days: int = 30
    data_dir: Path = Path("./data")
    # 部署在子路径下时填写，如 /translator（反向代理带着前缀原样转发）；本地开发留空。
    base_path: str = ""
    # 系统管理员的邮箱（ADR 0008），多个用英文逗号分隔，不区分大小写；为空时没有人是管理员。
    admin_emails: str = ""
    # OneLogin 的当前用户接口，后端带着浏览器的登录 Cookie 调用
    onelogin_userinfo_url: str = "http://onelogin:8000/api/userinfo"
    # 仅本地开发：不校验身份，所有人都当系统管理员
    auth_disabled: bool = False

    @property
    def admin_email_set(self) -> frozenset[str]:
        return frozenset(email.strip().casefold() for email in self.admin_emails.split(",") if email.strip())

    @field_validator("base_path")
    @classmethod
    def _normalize_base_path(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        if value and not value.startswith("/"):
            raise ValueError("BASE_PATH 必须以 / 开头，如 /translator")
        return value


@lru_cache
def get_settings() -> AppSettings:
    return AppSettings()
