#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按学校 + 课程检索复习资料与往年真题线索。

只做一件事：把 B 站上「这所学校这门课」的真实可用资源捞出来，并诚实标注获取难度。
不抓取、不镜像任何付费文档——付费/需登录的资源只给直达搜索链接，由用户自行决定。

用法：
    python school.py --school "宁夏大学" --course "数字电路" --out ./school
    python school.py --school "宁夏大学" --course "数字电路" --course "电路分析"
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bili_client import BiliClient, BiliError  # noqa: E402

# 资源类型判定：按标题特征把结果分类，用户一眼知道点进去是什么
KIND_RULES = [
    ("真题讲解", r"真题|原题|试卷|考题|期末题"),
    ("考前突击", r"突击|速成|一小时|2小时|两小时|救命|不挂|押题|考点总结"),
    ("系统课程", r"完整|全|系统|精讲|课程|零基础|入门|第.{1,3}[讲课章]"),
    ("习题讲解", r"习题|作业|题解|例题|刷题"),
    ("复习提纲", r"复习|提纲|总结|笔记|知识点|思维导图"),
]

# 资料渠道（不依赖网络，但学生真正需要知道的）
CHANNELS = [
    ("学校教务/课程平台", "部分学校在教务系统或超星学习通上挂历年试卷与答案，需校内账号", "免费·需校内网"),
    ("学院资料室 / 打印店", "很多学校周边打印店存有历年真题合集，按科目装订，几元一份", "线下·几元"),
    ("班级群 / 学长学姐", "最直接的渠道：往届同课程的复习资料、老师划的重点", "免费·需人脉"),
    ("学校图书馆", "部分教材配套习题解答、考研真题汇编可借阅", "免费·需借书证"),
    ("B 站 / 知乎 / 贴吧", "搜「学校名 + 课程名 + 期末」，常有人上传讲题视频或资料帖", "免费"),
    ("公开题库站", "如考试资料网、文库类站点，多为付费或需登录，注意甄别质量", "付费/需登录"),
]


DRIFT_RE = re.compile(r"加微信|私信|加群|QQ群|企鹅群|评论区|免费领|加我|领取|vx|VX|v信")
MATERIAL_RE = re.compile(r"资料|合集|整理|超全|真题|试卷|笔记|题库")


def risk_of(title: str, duration: int, play: int) -> list[str]:
    """识别「看起来是校内资源、实际是卖资料引流」的伪资源。

    典型特征：标题挂「XX大学 期末考试复习资料 超全整理」，点进去只有 1 分钟，
    实际是让你加微信/进群买资料。这类内容对复习零价值，必须显式标注。
    """
    out = []
    if duration and duration < 180 and MATERIAL_RE.search(title):
        out.append(f"时长仅 {duration // 60} 分{'钟' if duration < 60 else ''}，讲不完「全套资料」，大概率是引流")
    if DRIFT_RE.search(title):
        out.append("标题含导流话术（加群/私信/领取）")
    if duration and duration < 60:
        out.append("时长不足 1 分钟，不含实质内容")
    return out


def classify(title: str) -> str:
    for kind, pat in KIND_RULES:
        if re.search(pat, title):
            return kind
    return "其他相关"


def search_school(client: BiliClient, school: str, course: str,
                  per_query: int = 8, interval: float = 3.0) -> list[dict]:
    """多角度检索：校内真题 → 校内复习 → 课程本身 → 通用真题。"""
    queries = [
        (f"{school} {course} 期末", "校内·期末"),
        (f"{school} {course} 真题", "校内·真题"),
        (f"{school} {course}", "校内·课程"),
        (f"{course} 期末 真题 讲解", "通用·真题"),
        (f"{course} 期末 速成", "通用·突击"),
    ]
    out: dict[str, dict] = {}
    for q, tag in queries:
        print(f"  检索：{q}")
        try:
            res = client.search_videos(q, page=1, page_size=20)
        except BiliError as e:
            print(f"    失败：{e}", file=sys.stderr)
            time.sleep(interval)
            continue
        n = 0
        for v in res:
            title = v.get("title") or ""
            # 校内检索：标题或简介需真的出现学校名，避免搜出海量无关结果
            if tag.startswith("校内") and school not in title and school not in (v.get("desc") or ""):
                continue
            if v["bvid"] in out:
                out[v["bvid"]]["queries"].append(tag)
                continue
            out[v["bvid"]] = {
                "bvid": v["bvid"],
                "title": title,
                "url": v.get("url") or f"https://www.bilibili.com/video/{v['bvid']}",
                "up": v.get("up") or "",
                "duration": v.get("duration") or 0,
                "play": v.get("play") or 0,
                "pubdate": v.get("pubdate_str") or "",
                "kind": classify(title),
                "scope": "校内" if tag.startswith("校内") else "通用",
                "queries": [tag],
                "risk": risk_of(title, v.get("duration") or 0, v.get("play") or 0),
            }
            n += 1
            if n >= per_query:
                break
        time.sleep(interval)
    return list(out.values())


def build_links(school: str, course: str) -> list[dict]:
    """付费/需登录的资源只给搜索直达链接，不抓内容。"""
    from urllib.parse import quote
    q1 = quote(f"{school} {course} 期末 真题")
    q2 = quote(f"{school} {course} 试卷")
    q3 = quote(f"{school} {course} 复习资料")
    return [
        {"name": "百度文库", "note": "文档多，多数需下载券/会员",
         "url": f"https://wenku.baidu.com/search?word={q1}"},
        {"name": "道客巴巴", "note": "学生上传的复习资料较多",
         "url": f"https://www.doc88.com/search?q={q2}"},
        {"name": "知乎", "note": "搜「学校+课程+期末」常有人分享经验与资料",
         "url": f"https://www.zhihu.com/search?type=content&q={q3}"},
        {"name": "百度搜索", "note": "限定站内或文件类型，如加 filetype:pdf",
         "url": f"https://www.baidu.com/s?wd={q1}"},
        {"name": "B 站搜索", "note": "讲题视频往往比文档更好懂",
         "url": f"https://search.bilibili.com/all?keyword={q1}"},
    ]


CSS = """
*{box-sizing:border-box}body{margin:0;background:#f6f7f9;color:#1a1d21;
font:14px/1.65 -apple-system,"PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:28px 20px 60px}
h1{font-size:23px;margin:0 0 6px}h2{font-size:16px;margin:26px 0 12px;
padding-left:9px;border-left:3px solid #2f6fed}
.sub{color:#6b7280;font-size:13px}
.card{background:#fff;border:1px solid #e6e8eb;border-radius:10px;padding:14px 16px;margin-bottom:10px}
.row{display:flex;gap:12px;align-items:flex-start}
.k{flex:0 0 76px;font-size:12px;color:#2563eb;background:#eff6ff;border-radius:5px;
padding:2px 6px;text-align:center;height:fit-content}
.k.g{color:#047857;background:#ecfdf5}
.t{font-weight:600;margin-bottom:3px}
.t a{color:#1a1d21;text-decoration:none}.t a:hover{color:#2f6fed;text-decoration:underline}
.m{color:#6b7280;font-size:12.5px}
.item{display:flex;justify-content:space-between;gap:10px;padding:9px 0;border-bottom:1px dashed #eef0f3}
.item:last-child{border:0}
.tag{font-size:11.5px;padding:1px 7px;border-radius:999px;background:#f1f3f5;color:#4b5563}
.tag.in{background:#fef3c7;color:#92400e}
.empty{color:#6b7280;padding:14px 0;line-height:1.8}
.risk{margin-top:4px;font-size:12px;color:#b91c1c;background:#fef2f2;
display:inline-block;padding:2px 8px;border-radius:5px}
table{width:100%;border-collapse:collapse;background:#fff;border-radius:10px;overflow:hidden}
th,td{padding:10px 12px;text-align:left;border-bottom:1px solid #eef0f3;font-size:13px}
th{background:#fafbfc;color:#374151;font-weight:600}
"""


def render(school: str, course: str, items: list[dict], links: list[dict]) -> str:
    e = html.escape
    risky = [x for x in items if x.get("risk")]
    clean = [x for x in items if not x.get("risk")]
    in_school = [x for x in clean if x["scope"] == "校内"]
    general = [x for x in clean if x["scope"] != "校内"]
    real = [x for x in clean if x["kind"] == "真题讲解"]

    def li(x: dict) -> str:
        mins = f"{x['duration'] // 60} 分钟" if x["duration"] else "—"
        risk = x.get("risk") or []
        risk_html = (f'<div class="risk">⚠ {e("；".join(risk))}</div>' if risk else "")
        return (f'<div class="item"><div>'
                f'<div class="t"><a href="{e(x["url"])}" target="_blank" rel="noopener">{e(x["title"])}</a></div>'
                f'<div class="m">{e(x["up"])} · {e(mins)} · {x["play"]:,} 播放 · {e(x["pubdate"])}</div>'
                f'{risk_html}'
                f'</div><div style="white-space:nowrap">'
                f'<span class="tag {"in" if x["scope"] == "校内" else ""}">{e(x["scope"])}</span> '
                f'<span class="tag">{e(x["kind"])}</span></div></div>')

    in_school_solid = in_school
    in_school_risk = risky

    blocks = []
    if in_school_solid:
        blocks.append('<h2>本校相关资源</h2><div class="card">'
                      + "".join(li(x) for x in in_school_solid) + "</div>")
    if in_school_risk:
        blocks.append(
            '<h2>已排除的引流/无内容资源</h2>'
            '<div class="card" style="border-color:#fecaca;background:#fff9f9">'
            + "".join(li(x) for x in in_school_risk)
            + '<div class="m" style="margin-top:8px">这类视频标题挂「本校 + 全套资料」，'
              '实际要求加微信/进群付费；或时长不到 1 分钟、不含实质内容。不要在上面花钱或加群。</div></div>'
        )
    if not in_school_solid:
        blocks.append('<h2>本校相关资源</h2><div class="card empty">'
                      f'B 站上没有搜到「{e(school)}」{course}的真实课程录像或真题讲解。'
                      '这很正常——校内真题很少公开上传，主要流传在班级群、打印店和教务系统。'
                      '下面的通用资源同样适用于该校课程（考纲相近）。</div>')

    if real:
        blocks.append('<h2>真题讲解类</h2><div class="card">'
                      + "".join(li(x) for x in real) + "</div>")

    if general:
        blocks.append('<h2>通用课程与真题资源</h2><div class="card">'
                      + "".join(li(x) for x in general) + "</div>")

    docs = "".join(
        f'<div class="item"><div><div class="t"><a href="{e(l["url"])}" target="_blank" rel="noopener">'
        f'{e(l["name"])} · 搜索「{e(school)} {e(course)}」</a></div>'
        f'<div class="m">{e(l["note"])}</div></div></div>'
        for l in links
    )
    blocks.append(f'<h2>文档站直达搜索</h2><div class="card">{docs}</div>')

    rows = "".join(
        f"<tr><td><b>{e(n)}</b></td><td>{e(d)}</td><td>{e(t)}</td></tr>" for n, d, t in CHANNELS
    )
    blocks.append(
        '<h2>资料获取渠道（比脚本更重要）</h2>'
        '<table><tr><th style="width:150px">渠道</th><th>说明</th><th style="width:110px">成本</th></tr>'
        f'{rows}</table>'
        '<div class="card" style="margin-top:10px;color:#92400e;background:#fffbeb;border-color:#fde68a">'
        '<b>提醒</b>：往年真题的版权多属学校或出题老师，仅供个人复习，不要二次传播或售卖。'
        '另外，只刷真题不理解原理，遇到题型变化就失效——真题的用法是「验证掌握程度」，不是「替代学习」。</div>'
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(school)} · {e(course)} 复习资料</title><style>{CSS}</style></head>
<body><div class="wrap">
<h1>{e(school)} · {e(course)} 复习资料与真题线索</h1>
<div class="sub">共筛出 {len(items)} 条 B 站资源　·　本校可信 {len(in_school)} 条
　·　已排除引流/无内容 {len(risky)} 条　·　真题讲解 {len(real)} 条
　·　生成于 {time.strftime("%Y-%m-%d %H:%M")}</div>
{''.join(blocks)}
</div></body></html>"""


def main() -> None:
    ap = argparse.ArgumentParser(description="按学校 + 课程检索复习资料与真题线索")
    ap.add_argument("--school", required=True, help="学校名称，如「宁夏大学」")
    ap.add_argument("--course", action="append", required=True,
                    help="课程名，可重复传多个")
    ap.add_argument("--out", required=True, help="输出目录")
    ap.add_argument("--interval", type=float, default=3.0, help="请求间隔（秒）")
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    client = BiliClient(cache_dir=out / "cache", min_interval=args.interval)
    if client.guest:
        print("提示：游客模式下搜索可用，但结果数量受限；登录后更完整。")

    all_data = {}
    for course in args.course:
        print(f"\n=== {args.school} · {course} ===")
        items = search_school(client, args.school, course, interval=args.interval)
        links = build_links(args.school, course)
        all_data[course] = {"items": items, "links": links}
        page = out / f"{args.school}_{course}_复习资料.html"
        page.write_text(render(args.school, course, items, links), encoding="utf-8")
        ns = sum(1 for x in items if x["scope"] == "校内")
        print(f"  → {len(items)} 条（校内 {ns} 条）{page.name}")

    (out / "school_resources.json").write_text(
        json.dumps({"school": args.school, "courses": all_data}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    print(f"\n完成 → {out}")


if __name__ == "__main__":
    main()
