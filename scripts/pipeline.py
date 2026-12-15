# -*- coding: utf-8 -*-
"""端到端流水线：采集 → 分析 → 评分 → 报告。

用法：
    python pipeline.py --keywords "高等数学 速成" "数字电路 期末速成" --per-keyword 6 --out ./data/run1
    python pipeline.py --keywords "线代 速成" --per-keyword 5 --from-step analyze --out ./data/run1
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STEPS = ["collect", "analyze", "score", "summarize", "report"]


def run(cmd: list[str], title: str):
    print(f"\n{'=' * 62}\n▶ {title}\n{'=' * 62}")
    t0 = time.time()
    p = subprocess.run(cmd, cwd=str(HERE))
    if p.returncode != 0:
        print(f"✗ {title} 失败（exit {p.returncode}）", file=sys.stderr)
        sys.exit(p.returncode)
    print(f"✓ {title} 完成，用时 {time.time() - t0:.1f}s")


def main():
    ap = argparse.ArgumentParser(description="速成网课口碑评测：一键跑完采集→分析→评分→报告")
    ap.add_argument("--keywords", nargs="+", required=True, help='检索词，如 "高数 速成" "数电 期末"')
    ap.add_argument("--out", required=True, help="运行目录（缓存与产物都在这里）")
    ap.add_argument("--per-keyword", type=int, default=6)
    ap.add_argument("--max-comments", type=int, default=300)
    ap.add_argument("--max-danmaku", type=int, default=4000)
    ap.add_argument("--interval", type=float, default=1.2)
    ap.add_argument("--from-step", default="collect", choices=STEPS, help="从哪一步开始（复用已有产物）")
    ap.add_argument("--report-name", default="课程口碑报告")
    args = ap.parse_args()

    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    ds, an, rk = out / "dataset.jsonl", out / "analysis.json", out / "ranking.json"
    start = STEPS.index(args.from_step)
    py = sys.executable

    if start <= 0:
        run([py, str(HERE / "collect.py"), "--keywords", *args.keywords,
             "--per-keyword", str(args.per_keyword), "--max-comments", str(args.max_comments),
             "--max-danmaku", str(args.max_danmaku), "--interval", str(args.interval),
             "--with-subtitle", "--out", str(out)], "1/5 采集（评论·弹幕·字幕）")
    if start <= 1:
        run([py, str(HERE / "analyze.py"), "--in", str(ds), "--out", str(an)], "2/5 清洗·归因·提关键词")
    if start <= 2:
        run([py, str(HERE / "score.py"), "--in", str(an), "--out", str(rk)], "3/5 三维评分与排序")
    if start <= 3:
        run([py, str(HERE / "summarize.py"), "--in", str(out),
             "--out", str(out / "content.json")], "4/5 内容总结（据字幕）")
    if start <= 4:
        run([py, str(HERE / "report.py"), "--in", str(rk), "--meta", str(out / "meta.json"),
             "--content", str(out / "content.json"),
             "--outdir", str(out), "--name", args.report_name], "5/5 生成报告")

    html_path = out / f"{args.report_name}.html"
    print(f"\n全部完成 → {html_path}")
    if html_path.exists():
        data = json.loads(rk.read_text(encoding="utf-8"))
        top = data["videos"][0]
        print(f"综合最佳：{top['title']}（{top['score']:.0f} 分，置信度 {top['confidence']['label']}）")
        print(f"链接：{top['url']}")


if __name__ == "__main__":
    main()
