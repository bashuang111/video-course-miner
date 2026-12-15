#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把多次采集的 dataset 合并成一份：主批次为骨架，补充批次按 bvid 补空缺字段。

典型场景：弹幕接口被限流时先单独跑字幕批次，再和早先的弹幕批次合并，
避免因为一个接口被封就重采全部数据。

用法：
    python merge_dataset.py --main ./new/dataset.jsonl --extra ./old/dataset.jsonl \
                            --out ./new/dataset.jsonl
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def load(p: Path) -> dict[str, dict]:
    rows = {}
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            rows[r["bvid"]] = r
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description="合并多次采集的数据集")
    ap.add_argument("--main", required=True, help="主批次 dataset.jsonl（作为骨架）")
    ap.add_argument("--extra", nargs="+", required=True, help="补充批次，可多个")
    ap.add_argument("--out", default=None, help="默认就地覆盖 main")
    ap.add_argument("--fields", default="danmaku,comments,subtitles",
                    help="只补充这些字段，逗号分隔")
    args = ap.parse_args()

    fields = [f.strip() for f in args.fields.split(",") if f.strip()]
    main_p = Path(args.main)
    main_rows = load(main_p)

    added = {f: 0 for f in fields}
    for ep in args.extra:
        ex = load(Path(ep))
        for bvid, r in ex.items():
            if bvid not in main_rows:
                continue                     # 只补充已有视频，不新增条目
            for f in fields:
                if not main_rows[bvid].get(f) and r.get(f):
                    main_rows[bvid][f] = r[f]
                    added[f] += 1

    out = Path(args.out) if args.out else main_p
    with out.open("w", encoding="utf-8") as fh:
        for r in main_rows.values():
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    print(f"合并完成：{len(main_rows)} 个视频 → {out}")
    for f, n in added.items():
        print(f"  补充 {f}: {n} 个视频")
    miss = [b for b, r in main_rows.items() if not r.get("danmaku")]
    if miss:
        print(f"  仍无弹幕：{len(miss)} 个（{', '.join(miss[:5])}{' …' if len(miss) > 5 else ''}）")


if __name__ == "__main__":
    main()
