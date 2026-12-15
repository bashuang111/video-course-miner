#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给已有数据集补抓字幕（慢速、可断点续抓）。

为什么单独一个脚本：字幕接口（player/wbi/v2）与弹幕接口共享同一套风控，
批量采集时容易被一起掐断。把「补字幕」独立出来，用很慢的节奏单独跑，
成功率远高于混在采集主流程里。

用法：
    python fetch_subtitles.py --in ./data/run1 --interval 10 --pages 3
    python fetch_subtitles.py --in ./data/run1 --only BV1Vx411s7CE --force
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bili_client import BiliClient, BiliError  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description="慢速补抓字幕")
    ap.add_argument("--in", dest="indir", required=True, help="数据集目录")
    ap.add_argument("--interval", type=float, default=10.0, help="请求间隔（秒），宁慢勿快")
    ap.add_argument("--pages", type=int, default=3, help="每个视频最多抓几个分P")
    ap.add_argument("--only", nargs="*", default=None, help="只处理指定 bvid")
    ap.add_argument("--force", action="store_true", help="已有字幕也重抓")
    args = ap.parse_args()

    d = Path(args.indir)
    ds = d / "dataset.jsonl"
    if not ds.exists():
        sys.exit(f"找不到 {ds}")
    rows = [json.loads(l) for l in ds.read_text(encoding="utf-8").splitlines() if l.strip()]

    todo = [r for r in rows if args.force or not r.get("subtitles")]
    if args.only:
        todo = [r for r in todo if r["bvid"] in set(args.only)]
    if not todo:
        print("没有需要补字幕的视频")
        return

    client = BiliClient(cache_dir=d / "cache", min_interval=args.interval)
    print(f"待补字幕：{len(todo)} 个视频，间隔 {args.interval}s，每视频最多 {args.pages} P")
    if client.guest:
        print("  ⚠ 游客模式可能拿不到字幕（部分视频只对登录用户下发 AI 字幕）")

    ok = 0
    for i, rec in enumerate(todo, 1):
        title = (rec.get("title") or "")[:28]
        pages = (rec.get("pages") or [])[: args.pages]
        print(f"  ({i}/{len(todo)}) {rec['bvid']} {title}", flush=True)
        subs = []
        for p in pages:
            if not p.get("cid"):
                continue
            try:
                st = client.video_subtitles(rec["aid"], p["cid"])
            except BiliError as e:
                print(f"    P{p.get('page')} 失败：{e}", flush=True)
                break
            if st:
                subs.append({
                    "page": p.get("page"),
                    "part": p.get("part", ""),
                    "lang": st["lang"],
                    "is_ai": st["is_ai"],
                    "chars": len(st["text"]),
                    "text": st["text"],
                })
                print(f"    ✓ P{p.get('page')} {len(st['text'])} 字", flush=True)
        if subs:
            rec["subtitles"] = subs
            ok += 1
            # 每个成功立即落盘，中断也不丢
            with ds.open("w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
        else:
            print("    × 该视频无可用字幕", flush=True)

    print(f"\n完成：{ok}/{len(todo)} 个视频补到字幕　|　风控 {client.stats['bans']} 次")
    print(f"→ {ds}")


if __name__ == "__main__":
    main()
