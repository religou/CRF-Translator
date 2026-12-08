"""比较两份双语对照 PDF 的逐页文本，统计中文字符数并列出差异页，写成 Markdown 报告。

用法（仓库根目录）：
  uv run python scripts/compare_dual_pdfs.py --a <A.pdf> --b <B.pdf> --report <报告.md>
"""
import argparse
import difflib
import re
import sys
from pathlib import Path

CJK = re.compile(r"[\u4e00-\u9fff]")
MAX_DIFF_LINES = 12
MAX_LINE_CHARS = 120


def page_texts(path: Path) -> list[str]:
    import pymupdf

    with pymupdf.open(path) as doc:
        return [page.get_text() for page in doc]


def _clip(line: str) -> str:
    return line if len(line) <= MAX_LINE_CHARS else line[:MAX_LINE_CHARS] + "…"


def diff_summary(a: str, b: str) -> list[str]:
    lines = [
        line
        for line in difflib.unified_diff(a.splitlines(), b.splitlines(), lineterm="", n=0)
        if line[:1] in "+-" and not line.startswith(("+++", "---"))
    ]
    shown = [_clip(line) for line in lines[:MAX_DIFF_LINES]]
    if len(lines) > MAX_DIFF_LINES:
        shown.append(f"……另有 {len(lines) - MAX_DIFF_LINES} 行差异")
    return shown


def main() -> int:
    parser = argparse.ArgumentParser(description="比较两份双语对照 PDF")
    parser.add_argument("--a", required=True)
    parser.add_argument("--b", required=True)
    parser.add_argument("--report", required=True)
    args = parser.parse_args()

    path_a, path_b = Path(args.a).resolve(), Path(args.b).resolve()
    pages_a, pages_b = page_texts(path_a), page_texts(path_b)
    cjk_a = sum(len(CJK.findall(t)) for t in pages_a)
    cjk_b = sum(len(CJK.findall(t)) for t in pages_b)

    diff_pages = []
    for i in range(max(len(pages_a), len(pages_b))):
        text_a = pages_a[i] if i < len(pages_a) else ""
        text_b = pages_b[i] if i < len(pages_b) else ""
        if text_a != text_b:
            diff_pages.append((i + 1, text_a, text_b))

    out = [
        "# 双语对照 PDF 文本比较",
        "",
        "| | A | B |",
        "| --- | --- | --- |",
        f"| 文件 | `{path_a}` | `{path_b}` |",
        f"| 页数 | {len(pages_a)} | {len(pages_b)} |",
        f"| 中文字符数 | {cjk_a} | {cjk_b} |",
        "",
        f"文本不同的页：{len(diff_pages)} 页"
        + (f"（{', '.join(str(p) for p, _, _ in diff_pages)}）" if diff_pages else ""),
        "",
    ]
    for page_no, text_a, text_b in diff_pages:
        out += [
            f"## 第 {page_no} 页",
            "",
            f"中文字符数：A {len(CJK.findall(text_a))}，B {len(CJK.findall(text_b))}",
            "",
            "```diff",
            *diff_summary(text_a, text_b),
            "```",
            "",
        ]

    report = Path(args.report)
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text("\n".join(out), encoding="utf-8")
    print(f"已写出报告：{report.resolve()}（差异页 {len(diff_pages)}，中文字符 A={cjk_a} B={cjk_b}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
