"""端到端冒烟验收：预置全局术语和项目术语 → 在项目里上传 PDF → 轮询翻译任务 → 下载双语对照 PDF → 检查期望译文。

需要服务已启动并能访问大模型网关。用法（仓库根目录）：
  uv run python scripts/e2e_smoke.py --pdf <文件.pdf> --direction en2zh --table-text on \
      --project SHR-E2E --project-term "Adverse Event=不良事件（AE）" \
      --out data/e2e/out.pdf --expect 知情同意签署日期 --expect 受试者识别号
项目不存在时自动新建；--project-term 加到该项目的项目术语库（双向），可多次。
失败或期望译文未命中时退出码非 0。
"""
import argparse
import sys
import time
from pathlib import Path

import httpx

# (中文, 英文, 适用方向)。'subject id' 故意小写，用来验证英文匹配不区分大小写。
PRESET_TERMS = [
    ("知情同意签署日期", "Informed Consent Date", "both"),
    ("受试者识别号", "subject id", "en2zh"),
    ("不良事件", "Adverse Event", "both"),
]

POLL_SECONDS = 10
TERMINAL = {"succeeded", "failed", "cancelled"}


def add_terms(client: httpx.Client, path: str, label: str, terms) -> None:
    for zh, en, direction in terms:
        resp = client.post(path, json={"zh": zh, "en": en, "applicable_direction": direction})
        if resp.status_code == 201:
            print(f"已添加{label}：{en} → {zh}（{direction}）")
        elif resp.status_code == 409:
            print(f"{label}已存在，跳过：{en} → {zh}（{resp.json()['detail']['message']}）")
        else:
            resp.raise_for_status()


def ensure_project(client: httpx.Client, code: str) -> int:
    for project in client.get("/api/projects", params={"q": code, "page_size": 200}).json()["items"]:
        if project["code"].lower() == code.lower():
            return project["id"]
    resp = client.post("/api/projects", json={"code": code})
    resp.raise_for_status()
    print(f"已新建项目：{code}")
    return resp.json()["id"]


def upload(client: httpx.Client, args: argparse.Namespace, project_id: int) -> dict:
    pdf = Path(args.pdf)
    with pdf.open("rb") as fh:
        resp = client.post(
            f"/api/projects/{project_id}/jobs",
            files={"file": (pdf.name, fh, "application/pdf")},
            data={
                "direction": args.direction,
                "translate_table_text": str(args.table_text == "on").lower(),
                "auto_extract_terms": str(args.auto_extract == "on").lower(),
            },
        )
    resp.raise_for_status()
    return resp.json()


def wait_for_job(client: httpx.Client, job_id: int) -> dict:
    while True:
        job = client.get(f"/api/jobs/{job_id}").json()
        print(
            f"[{time.strftime('%H:%M:%S')}] 任务 {job_id}：{job['status_label']}"
            f" 排队位置={job['queue_position']} 进度={job['progress']:.1f}"
            f" 阶段={job['stage_label']}",
            flush=True,
        )
        if job["status"] in TERMINAL:
            return job
        time.sleep(POLL_SECONDS)


def extract_text(path: Path) -> str:
    import pymupdf

    with pymupdf.open(path) as doc:
        return "\n".join(page.get_text() for page in doc)


def main() -> int:
    parser = argparse.ArgumentParser(description="端到端冒烟验收")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--pdf", required=True)
    parser.add_argument("--direction", default="en2zh", choices=["en2zh", "zh2en"])
    parser.add_argument("--table-text", default="on", choices=["on", "off"])
    parser.add_argument("--auto-extract", default="off", choices=["on", "off"])
    parser.add_argument("--project", default="SHR-E2E", help="项目方案编号，不存在时新建")
    parser.add_argument("--project-term", action="append", default=[], help="项目术语 英文=中文，可多次")
    parser.add_argument("--out", help="双语对照 PDF 下载路径")
    parser.add_argument("--expect", action="append", default=[], help="期望出现的译文，可多次")
    parser.add_argument(
        "--expect-error", help="期望任务失败且 error_message 等于该文本（用于扫描件等失败场景）"
    )
    args = parser.parse_args()

    started = time.monotonic()
    with httpx.Client(base_url=args.base_url, timeout=httpx.Timeout(60, write=600)) as client:
        add_terms(client, "/api/terms", "全局术语", PRESET_TERMS)
        project_id = ensure_project(client, args.project)
        project_terms = [(zh, en, "both") for en, zh in (t.split("=", 1) for t in args.project_term)]
        add_terms(client, f"/api/projects/{project_id}/terms", "项目术语", project_terms)
        job = upload(client, args, project_id)
        print(f"已上传，任务 id={job['id']}，排队位置={job['queue_position']}", flush=True)
        job = wait_for_job(client, job["id"])
        elapsed = time.monotonic() - started
        print(f"任务结束：{job['status_label']}，耗时 {elapsed:.0f} 秒")

        if args.expect_error is not None:
            ok = job["status"] == "failed" and job["error_message"] == args.expect_error
            print(f"失败原因：{job['error_message']}；符合期望：{ok}")
            return 0 if ok else 1

        if job["status"] != "succeeded":
            print(f"失败原因：{job['error_message']}")
            return 1
        if not args.out:
            return 0
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        with client.stream("GET", f"/api/jobs/{job['id']}/dual") as resp:
            resp.raise_for_status()
            with out.open("wb") as fh:
                for chunk in resp.iter_bytes():
                    fh.write(chunk)
    print(f"双语对照 PDF：{out.resolve()}")

    text = extract_text(out)
    missing = []
    for expected in args.expect:
        hits = text.count(expected)
        print(f"期望译文 '{expected}'：命中 {hits} 次")
        if hits == 0:
            missing.append(expected)
    print(f"总耗时 {time.monotonic() - started:.0f} 秒")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
