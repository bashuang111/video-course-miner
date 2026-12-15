# -*- coding: utf-8 -*-
"""采集层：按关键词搜索候选课程视频，落盘其元数据 / 评论 / 弹幕。

产出：<out>/dataset.jsonl（每行一个视频，含全部原始文本）+ <out>/meta.json

用法：
    python collect.py --keywords "高等数学 速成" "数电 期末速成" --per-keyword 8 --out ./data/run1
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bili_client import BiliClient, BiliError, strip_tags  # noqa: E402

LEX = Path(__file__).resolve().parent.parent / "references" / "lexicon.json"


def load_lexicon() -> dict:
    return json.loads(LEX.read_text(encoding="utf-8"))


def relevance_ok(video: dict, keyword: str, lex: dict) -> bool:
    """相关性闸门：标题/简介里必须出现关键词中的学科词，避免搜出无关视频。"""
    blob = (video.get("title", "") + " " + video.get("desc", "")).lower()
    subj_terms = [t.lower() for t in keyword.replace("+", " ").split() if len(t) > 1]
    # 去掉「速成/期末」这类类型词，只看学科词
    type_tags = [t.lower() for t in lex["course_type_tags"]]
    subj_terms = [t for t in subj_terms if not any(t in tt or tt in t for tt in type_tags)]
    if not subj_terms:  # 关键词本身就是类型词，此时不做相关性过滤
        return True
    return any(t in blob for t in subj_terms)


def type_tag_ok(video: dict, lex: dict) -> bool:
    blob = (video.get("title", "") + " " + video.get("desc", "")).lower()
    return any(t.lower() in blob for t in lex["course_type_tags"])


def main():
    ap = argparse.ArgumentParser(description="采集 B 站课程类视频的评论与弹幕")
    ap.add_argument("--keywords", nargs="+", default=None, help="搜索关键词，可多个")
    ap.add_argument("--per-keyword", type=int, default=8, help="每个关键词保留的视频数")
    ap.add_argument("--search-pages", type=int, default=2, help="每个关键词搜索几页（每页20）")
    ap.add_argument("--max-comments", type=int, default=300, help="每个视频一级评论上限")
    ap.add_argument("--max-subs", type=int, default=500, help="每个视频楼中楼上限")
    ap.add_argument("--max-danmaku", type=int, default=4000, help="每个视频弹幕上限")
    ap.add_argument("--max-pages", type=int, default=3, help="多P课程最多抓几P的弹幕")
    ap.add_argument("--min-duration", type=int, default=180, help="最短时长(秒)，过滤切片/预告")
    ap.add_argument("--max-duration", type=int, default=43200, help="最长时长(秒)")
    ap.add_argument("--no-type-filter", action="store_true", help="不强制标题含速成/期末等类型词")
    ap.add_argument("--interval", type=float, default=1.5, help="请求最小间隔(秒)；弹幕接口敏感，建议≥2")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--skip-danmaku", action="store_true",
                    help="跳过弹幕采集：dm/list.so 是 B 站限流最严的接口，风控中断时先单独跑字幕")
    ap.add_argument("--skip-comments", action="store_true",
                    help="跳过评论采集：评论接口对登录账号最敏感，先抓字幕/弹幕可显著降低风控")
    ap.add_argument("--with-subtitle", action="store_true",
                    help="同时抓取每 P 的字幕（内容总结用，需登录；显著增加请求量）")
    ap.add_argument("--subtitle-pages", type=int, default=8,
                    help="最多抓几个分P的字幕")
    ap.add_argument("--cookie", default=None,
                    help="B 站 Cookie（默认自动读取本地配置；未登录则游客模式）")
    ap.add_argument("--repair", action="store_true",
                    help="修补模式：读取已有 dataset.jsonl，补抓弹幕/评论为空的视频（风控中断后用）")
    args = ap.parse_args()

    lex = load_lexicon()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    client = BiliClient(cache_dir=out / "cache", min_interval=args.interval,
                        cookie=args.cookie)
    if client.guest:
        print("  ⚠ 游客模式：B 站每个视频只返回 3 条评论且无法翻页，"
              "评价证据将主要来自弹幕。\n"
              "    如需完整评论，先运行 python login.py 登录一次。")
    else:
        print(f"  ✓ 已登录：评论按每页 20 条翻页采集（请求间隔自动 ≥{client.min_interval:.1f}s）")

    if args.repair:
        repair(out, client, args)
        return
    if not args.keywords:
        ap.error("需要 --keywords，或使用 --repair 修补已有数据集")

    picked: dict[str, dict] = {}
    for kw in args.keywords:
        cands = []
        for page in range(1, args.search_pages + 1):
            try:
                cands += client.search_videos(kw, page=page, page_size=20)
            except BiliError as e:
                print(f"  ! 搜索失败 {kw} p{page}: {e}", file=sys.stderr)
            if len(cands) >= args.per_keyword * 4:
                break
        # 去重 → 相关性/类型/时长过滤 → 按播放量排序取前 N
        seen = set()
        kept = []
        for v in cands:
            if v["bvid"] in seen or v["bvid"] in picked:
                continue
            seen.add(v["bvid"])
            if not relevance_ok(v, kw, lex):
                continue
            if not args.no_type_filter and not type_tag_ok(v, lex):
                continue
            if not (args.min_duration <= v["duration"] <= args.max_duration):
                continue
            kept.append(v)
        kept.sort(key=lambda x: -x["play"])
        kept = kept[: args.per_keyword]
        print(f"[{kw}] 候选中 {len(cands)} → 过闸 {len(kept)}")
        for v in kept:
            v["query"] = kw
            picked[v["bvid"]] = v

    if not picked:
        print("没有命中任何视频，请放宽关键词或加 --no-type-filter", file=sys.stderr)
        sys.exit(2)

    total = len(picked)
    rows = []
    for i, (bvid, base) in enumerate(picked.items(), 1):
        print(f"  ({i}/{total}) 抓取 {bvid} {base['title'][:34]}", flush=True)
        try:
            info = client.video_info(bvid)
        except BiliError as e:
            print(f"    跳过：{e}", file=sys.stderr)
            continue

        # 合并搜索结果与详情（详情更权威）
        rec = {**base, **{k: v for k, v in info.items() if k not in ("keyword",)}}
        rec["title"] = strip_tags(info["title"]) or base["title"]

        # 评论
        if args.skip_comments:
            rec["comments"] = []
        else:
            try:
                rec["comments"] = client.video_comments(
                    info["aid"], max_roots=args.max_comments, max_subs=args.max_subs
                )
            except BiliError as e:
                print(f"    评论失败：{e}", file=sys.stderr)
                rec["comments"] = []

        # 弹幕：多 P 课程按 P 累加
        dm, pages = [], info.get("pages") or [{"cid": info["cid"]}]
        for p in ([] if args.skip_danmaku else pages[: args.max_pages]):
            if not p.get("cid"):
                continue
            try:
                dm += client.video_danmaku(p["cid"], max_items=args.max_danmaku)
            except BiliError as e:
                print(f"    弹幕失败 cid={p.get('cid')}：{e}", file=sys.stderr)
            if len(dm) >= args.max_danmaku * 1.5:
                break
        rec["danmaku"] = dm[: int(args.max_danmaku * 1.5)]

        # 字幕：内容总结的知识来源（逐 P）
        if args.with_subtitle:
            subs = []
            for p in pages[: args.subtitle_pages]:
                if not p.get("cid"):
                    continue
                st = client.video_subtitles(info["aid"], p["cid"])
                if st:
                    subs.append({
                        "page": p.get("page"),
                        "part": p.get("part", ""),
                        "lang": st["lang"],
                        "is_ai": st["is_ai"],
                        "chars": len(st["text"]),
                        "text": st["text"],
                    })
            rec["subtitles"] = subs
            got = sum(x["chars"] for x in subs)
            print(f"    字幕：{len(subs)}/{min(len(pages), args.subtitle_pages)} P，共 {got} 字")
        rec["collected_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
        rows.append(rec)
        time.sleep(0.3)

    ds = out / "dataset.jsonl"
    with ds.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # 注意：绝不可直接把 vars(args) 写进 meta —— 若用户用 --cookie 传入凭证，
    # 或 --out 指向含用户名的绝对路径，都会随数据文件一起泄露。
    safe_cfg = {k: v for k, v in vars(args).items() if k not in ("cookie",)}
    for k in ("out",):
        if safe_cfg.get(k):
            safe_cfg[k] = Path(safe_cfg[k]).name

    meta = {
        "run_id": out.name,
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "keywords": args.keywords,
        "config": safe_cfg,
        "videos": len(rows),
        "comments": sum(len(r.get("comments") or []) for r in rows),
        "danmaku": sum(len(r.get("danmaku") or []) for r in rows),
        "subtitle_chars": sum(x.get("chars", 0) for r in rows for x in (r.get("subtitles") or [])),
        "videos_with_subtitle": sum(1 for r in rows if r.get("subtitles")),
        "client_stats": client.stats,
        "guest": client.guest,
        "login_mode": "游客" if client.guest else "已登录",
    }
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"\n完成：{len(rows)} 个视频 / {meta['comments']} 条评论 / {meta['danmaku']} 条弹幕 → {ds}"
    )
    print(f"请求 {client.stats['requests']} 次，重试 {client.stats['retries']} 次，"
          f"缓存命中 {client.stats['cache_hits']} 次，风控 {client.stats['bans']} 次"
          f"　|　{meta['login_mode']}模式")


def repair(out: Path, client: BiliClient, args):
    """补抓缺失数据：只处理弹幕为空或评论缺失的视频，已采到的直接跳过。"""
    ds = out / "dataset.jsonl"
    if not ds.exists():
        sys.exit(f"找不到 {ds}，无法修补")
    rows = [json.loads(l) for l in ds.read_text(encoding="utf-8").splitlines() if l.strip()]
    todo = [r for r in rows if not r.get("danmaku")]
    print(f"待修补 {len(todo)}/{len(rows)} 个视频（弹幕为空）")
    for i, rec in enumerate(todo, 1):
        print(f"  ({i}/{len(todo)}) {rec['bvid']} {rec['title'][:30]}", flush=True)
        pages = rec.get("pages") or [{"cid": rec.get("cid")}]
        dm = []
        for p in pages[: args.max_pages]:
            if not p.get("cid"):
                continue
            try:
                dm += client.video_danmaku(p["cid"], max_items=args.max_danmaku)
            except BiliError as e:
                print(f"    弹幕仍失败：{e}", file=sys.stderr)
                break
            if len(dm) >= args.max_danmaku * 1.5:
                break
        if dm:
            rec["danmaku"] = dm[: int(args.max_danmaku * 1.5)]

        # 字幕：内容总结的知识来源（逐 P）
        if args.with_subtitle:
            subs = []
            for p in pages[: args.subtitle_pages]:
                if not p.get("cid"):
                    continue
                st = client.video_subtitles(info["aid"], p["cid"])
                if st:
                    subs.append({
                        "page": p.get("page"),
                        "part": p.get("part", ""),
                        "lang": st["lang"],
                        "is_ai": st["is_ai"],
                        "chars": len(st["text"]),
                        "text": st["text"],
                    })
            rec["subtitles"] = subs
            got = sum(x["chars"] for x in subs)
            print(f"    字幕：{len(subs)}/{min(len(pages), args.subtitle_pages)} P，共 {got} 字")
            rec["repaired_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            # 每成功一个就落盘，避免中途被风控打断导致前功尽弃
            with ds.open("w", encoding="utf-8") as f:
                for r in rows:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            print(f"    ✓ 补到 {len(rec['danmaku'])} 条弹幕", flush=True)
    ok = sum(1 for r in rows if r.get("danmaku"))
    print(f"修补完成：{ok}/{len(rows)} 个视频有弹幕数据；风控次数 {client.stats['bans']}")


if __name__ == "__main__":
    main()
