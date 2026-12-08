"""用当前配置真实调用一次大模型网关，确认能返回非空译文。只打印译文，绝不打印配置。

用法（仓库根目录）：uv run python scripts/check_llm.py
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def main() -> int:
    from pdf2zh_next.translator import get_translator

    from backend.config import get_settings
    from backend.enums import TranslationDirection
    from backend.translation import TranslateRequest, build_pdf2zh_settings

    tmp = Path(tempfile.gettempdir())
    req = TranslateRequest(
        input_pdf=tmp / "check_llm.pdf",
        output_dir=tmp,
        direction=TranslationDirection.en2zh,
        glossary_csv=None,
        translate_table_text=False,
        auto_extract_terms=False,
    )
    try:
        settings = build_pdf2zh_settings(get_settings(), req)
        settings.validate_settings()
        result = get_translator(settings).translate("Subject ID", ignore_cache=True)
    except Exception as exc:
        print(f"调用失败：{type(exc).__name__}: {exc}")
        return 1
    print(f"译文：{result}")
    print(f"非空：{bool(result and result.strip())}")
    return 0 if result and result.strip() else 1


if __name__ == "__main__":
    sys.exit(main())
