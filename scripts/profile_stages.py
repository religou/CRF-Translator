"""按阶段统计一次真实翻译的耗时，用来找性能瓶颈。

用法：uv run python scripts/profile_stages.py --pdf <文件> [--pages 10] [--ignore-cache]
"""
import argparse
import asyncio
import sys
import tempfile
import time
from pathlib import Path

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.config import get_settings  # noqa: E402
from backend.enums import TranslationDirection  # noqa: E402
from backend.translation import TranslateRequest, build_pdf2zh_settings  # noqa: E402


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--pages", type=int, default=0, help="只取前 N 页，0 表示全部")
    parser.add_argument("--ignore-cache", action="store_true")
    args = parser.parse_args()

    from pdf2zh_next.high_level import do_translate_async_stream

    work = Path(tempfile.mkdtemp(prefix="profile-"))
    src = Path(args.pdf)
    if args.pages:
        doc = pymupdf.open(src)
        sub = pymupdf.open()
        sub.insert_pdf(doc, to_page=args.pages - 1)
        src = work / "input.pdf"
        sub.save(src)
    req = TranslateRequest(
        input_pdf=src,
        output_dir=work / "out",
        direction=TranslationDirection.en2zh,
        glossary_csv=None,
        translate_table_text=False,
        auto_extract_terms=False,
    )
    settings = build_pdf2zh_settings(get_settings(), req)
    settings.translation.ignore_cache = args.ignore_cache

    t0 = time.perf_counter()
    stages: dict[str, list[float]] = {}
    order: list[str] = []
    async for event in do_translate_async_stream(settings, src):
        now = time.perf_counter() - t0
        kind = event.get("type")
        if kind in ("progress_start", "progress_update", "progress_end"):
            name = event.get("stage") or "?"
            key = f"{event.get('part_index')}/{event.get('total_parts')} {name}"
            if key not in stages:
                stages[key] = [now, now]
                order.append(key)
            stages[key][1] = now
        elif kind == "error":
            print("error:", event.get("error"))
        elif kind == "finish":
            break
    total = time.perf_counter() - t0
    print(f"总耗时 {total:.1f}s，页数 {pymupdf.open(src).page_count}")
    prev_end = 0.0
    for key in order:
        start, end = stages[key]
        print(f"{end - prev_end:8.1f}s  {key}")
        prev_end = end


if __name__ == "__main__":
    asyncio.run(main())
