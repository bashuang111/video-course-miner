# -*- coding: utf-8 -*-
"""呈现层：ranking.json → 可视化 HTML 报告 + Markdown 摘要。

HTML 为单文件、零外部依赖（不引用 CDN、不加载封面图），可离线打开、可直接打印成 PDF。
"""
from __future__ import annotations

import argparse
import html
import json
import math
from pathlib import Path

DIM_COLOR = {
    "clarity": "#2563eb",
    "practical": "#0d9488",
    "helpful": "#d97706",
    "outdated": "#7c3aed",
    "negative": "#dc2626",
    "content": "#64748b",
}
DIM_LABEL = {
    "clarity": "讲得清楚",
    "practical": "内容实用",
    "helpful": "学习有帮助",
    "outdated": "时效性",
    "negative": "负面",
    "content": "内容词",
}

CSS = """
:root{
  --bg:#f5f6f8; --card:#ffffff; --ink:#101828; --sub:#5b6472; --line:#e5e8ee;
  --blue:#2563eb; --teal:#0d9488; --amber:#d97706; --red:#dc2626; --purple:#7c3aed;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
  font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;
  line-height:1.65;-webkit-font-smoothing:antialiased}
.wrap{max-width:1080px;margin:0 auto;padding:36px 22px 64px}
header{padding:6px 0 22px;border-bottom:1px solid var(--line);margin-bottom:24px}
h1{font-size:26px;margin:0 0 8px;letter-spacing:-.3px}
.meta{color:var(--sub);font-size:13px;display:flex;flex-wrap:wrap;gap:6px 18px}
.meta b{color:var(--ink);font-weight:600}
h2{font-size:17px;margin:38px 0 14px;display:flex;align-items:center;gap:9px}
h2::before{content:"";width:3px;height:16px;background:var(--blue);border-radius:2px}
h3{font-size:15px;margin:0 0 10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px;
  box-shadow:0 1px 2px rgba(16,24,40,.04)}
.grid4{display:grid;grid-template-columns:repeat(auto-fit,minmax(238px,1fr));gap:14px}
.pick{position:relative;overflow:hidden}
.pick .tag{display:inline-block;font-size:11px;font-weight:600;padding:2px 8px;border-radius:99px;
  background:#eef2ff;color:#3730a3;margin-bottom:8px}
.pick .name{font-size:15px;font-weight:650;line-height:1.45;margin-bottom:6px}
.pick .name a{color:var(--ink);text-decoration:none;border-bottom:1px solid var(--line)}
.pick .name a:hover{border-color:var(--blue);color:var(--blue)}
.pick .big{font-size:32px;font-weight:700;letter-spacing:-1px;line-height:1}
.pick .why{font-size:12.5px;color:var(--sub);margin-top:8px}
.course{margin-bottom:14px}
.course .head{display:flex;gap:12px;align-items:flex-start;justify-content:space-between;flex-wrap:wrap}
.course .rank{flex:0 0 30px;height:30px;border-radius:8px;background:#eef2ff;color:#3730a3;
  font-weight:700;font-size:14px;display:grid;place-items:center}
.course h3{flex:1;min-width:200px;margin:0;font-size:15.5px;line-height:1.5}
.course h3 a{color:var(--ink);text-decoration:none}
.course h3 a:hover{color:var(--blue)}
.total{font-size:26px;font-weight:700;letter-spacing:-.5px}
.total small{font-size:12px;color:var(--sub);font-weight:400;letter-spacing:0}
.bars{margin:12px 0 6px;display:grid;gap:7px}
.bar{display:grid;grid-template-columns:66px 1fr 42px;gap:9px;align-items:center;font-size:12.5px}
.bar .track{height:7px;background:#eef0f4;border-radius:99px;overflow:hidden}
.bar .fill{height:100%;border-radius:99px}
.chips{display:flex;flex-wrap:wrap;gap:5px;margin-top:9px}
.chip{font-size:11.5px;padding:2px 8px;border-radius:99px;border:1px solid var(--line);background:#fafbfc;color:var(--sub)}
.cbox{margin:10px 0 0;padding:11px 13px;background:#f8fafc;border:1px solid #e8ecf1;border-radius:8px}
.ctitle{font-size:12.5px;font-weight:600;color:#0f172a;margin-bottom:6px}
.ctitle span{font-weight:400;color:var(--sub);margin-left:6px;font-size:11.5px}
.cline{font-size:12.5px;color:#334155;line-height:1.75;margin-top:3px}
.cline b{display:inline-block;min-width:44px;color:#2563eb;font-weight:600;margin-right:6px}
.cline.miss b{color:#b45309}.cline.miss{color:#92400e}
.cflag{display:inline-block;font-size:11px;padding:1px 7px;margin:2px 4px 0 0;
border-radius:99px;background:#fef3c7;color:#92400e}
.cquote{margin-top:7px;padding:6px 10px;border-left:3px solid #cbd5e1;
background:#fff;color:#475569;font-size:12.5px;line-height:1.6}
.quote{margin:10px 0 0;padding:9px 12px;background:#fafbfc;border-left:3px solid var(--line);
  border-radius:0 8px 8px 0;font-size:12.5px;color:#3d4655}
.quote .src{color:#9aa1ad;font-size:11px;margin-left:6px}
.quote.pos{border-left-color:var(--teal)}
.quote.neg{border-left-color:var(--red)}
.warn{font-size:12px;color:#b45309;background:#fffbeb;border:1px solid #fde68a;
  border-radius:8px;padding:6px 10px;margin-top:9px}
.avoid .course{border-left:3px solid #fca5a5}
.cloud{display:flex;flex-wrap:wrap;gap:8px 12px;align-items:baseline}
.cloud span{font-weight:600;line-height:1.3}
.legend{display:flex;gap:14px;flex-wrap:wrap;font-size:12px;color:var(--sub);margin-bottom:12px}
.legend i{display:inline-block;width:9px;height:9px;border-radius:3px;margin-right:5px}
table{width:100%;border-collapse:collapse;font-size:12.8px}
th,td{text-align:left;padding:7px 9px;border-bottom:1px solid var(--line);vertical-align:top}
th{color:var(--sub);font-weight:600;background:#fafbfc}
td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.note{font-size:12.5px;color:var(--sub)}
.note b{color:var(--ink)}
ul.tight{margin:6px 0 0;padding-left:20px;font-size:13px;color:#3d4655}
ul.tight li{margin:3px 0}
footer{margin-top:40px;padding-top:18px;border-top:1px solid var(--line);font-size:12px;color:#8a919c}
.pill{display:inline-block;font-size:11px;padding:1px 7px;border-radius:99px;font-weight:600}
.pill.h{background:#ecfdf5;color:#047857}
.pill.m{background:#fffbeb;color:#b45309}
.pill.l{background:#fef2f2;color:#b91c1c}
@media print{body{background:#fff}.card{box-shadow:none}}
"""


def esc(s) -> str:
    return html.escape(str(s or ""))


def score_bar(label: str, val: float, color: str) -> str:
    return (
        f'<div class="bar"><span>{esc(label)}</span>'
        f'<div class="track"><div class="fill" style="width:{max(2, min(100, val)):.0f}%;background:{color}"></div></div>'
        f'<span class="n">{val:.0f}</span></div>'
    )


def conf_pill(level: int, label: str) -> str:
    cls = {3: "h", 2: "m", 1: "l"}[level]
    return f'<span class="pill {cls}">置信度 {esc(label)}</span>'


def content_block(c: dict) -> str:
    """把 summarize.py 的产出渲染成「内容速览」区块。"""
    if not c:
        return ""
    st = c.get("style") or {}
    pt = c.get("points") or {}
    outline = c.get("outline") or []
    parts = " → ".join(
        f'{esc(o["part"])}（{o["minutes"]:.0f}′）'
        for o in outline[:6] if not o.get("thin")
    ) or "—"
    thin = [o for o in outline if o.get("thin")]
    # 只抓了部分分P 时，必须说明覆盖范围，否则「未涉及」会被误读成「课程没讲」
    partial_hint = "　·　仅前几 P，未覆盖全片" if c.get("partial") else ""
    core = "、".join(pt.get("core_terms") or [])[:120]
    auto = "、".join(t["term"] for t in (pt.get("auto_terms") or [])[:10])
    missing = "、".join(pt.get("missing_groups") or [])
    cov = pt.get("group_coverage")
    flags = "".join(f'<span class="cflag">{esc(f)}</span>' for f in (st.get("flags") or []))
    ks = (c.get("key_sentences") or [])[:1]
    quote = (f'<div class="cquote">“{esc(ks[0]["text"])}”</div>' if ks else "")
    thin_note = (
        f'<div class="warn">有 {len(thin)} 个分P 时长不足 1 分钟（{esc("、".join(o["part"] for o in thin[:3]))}），'
        f'属于试看/导流片段，不是实际讲授内容</div>' if thin else ""
    )
    return f"""
      <div class="cbox">
        <div class="ctitle">内容速览<span>· 据 {c.get('subtitle_pages', 0)}{'/' + str(c['pages']) if c.get('partial') else ''} 段字幕（{c.get('subtitle_chars', 0):,} 字）自动提取{partial_hint}</span></div>
        <div class="cline"><b>章节</b>{parts}</div>
        <div class="cline"><b>讲法</b>语速{esc(st.get('speed', '—'))} {st.get('chars_per_min', 0)} 字/分 ·
          例题 {st.get('例题密度', 0)} 处/千字 · 推导 {st.get('推导密度', 0)} 处/千字 ·
          口语冗余 {st.get('口语冗余', 0)}%</div>
        <div class="cline"><b>考点</b>{esc(core) or esc(auto) or '—'}{f'　<span style="color:#6b7280">（覆盖 {cov:.0%}）</span>' if cov is not None else ''}</div>
        {f'<div class="cline miss"><b>{"本段未涉及" if c.get("partial") else "未涉及"}</b>{esc(missing)}</div>' if missing else ''}
        {f'<div class="cline">{flags}</div>' if flags else ''}
        {quote}
        {thin_note}
      </div>"""


def course_card(r: dict, rank: int | None, dim_labels: dict, content: dict | None = None) -> str:
    rk = f'<div class="rank">{rank}</div>' if rank else ""
    bars = "".join(
        [
            score_bar("讲得清楚", r["scores"]["clarity"], DIM_COLOR["clarity"]),
            score_bar("内容实用", r["scores"]["practical"], DIM_COLOR["practical"]),
            score_bar("学习帮助", r["scores"]["helpful"], DIM_COLOR["helpful"]),
        ]
    )
    chips = "".join(
        f'<span class="chip" style="border-color:{DIM_COLOR.get(k["dim"], "#e5e8ee")}33;'
        f'color:{DIM_COLOR.get(k["dim"], "#64748b")}">{esc(k["word"])}·{k["count"]}</span>'
        for k in (r["keywords"] or [])[:8]
    )
    quotes = []
    for d in ("clarity", "helpful", "practical"):
        ev = (r["evidence"].get(d) or {}).get("positive") or []
        if ev:
            q = ev[0]
            quotes.append(
                f'<div class="quote pos">“{esc(q["text"])}”'
                f'<span class="src">{esc(DIM_LABEL[d])} · {esc(q["kind"])} · 赞{q["likes"]}</span></div>'
            )
            break
    neg = (r["evidence"].get("clarity") or {}).get("negative") or []
    if neg and r["scores"]["clarity"] < 62:
        q = neg[0]
        quotes.append(
            f'<div class="quote neg">“{esc(q["text"])}”<span class="src">主要质疑 · 赞{q["likes"]}</span></div>'
        )
    warn = "".join(f'<div class="warn">{esc(w)}</div>' for w in (r["warnings"] or [])[:2])
    gap = (r.get("signals") or {}).get("duration_gap") or 0
    gap_html = (
        f'<div class="warn">标题宣称 {(r["signals"]["claimed_hours"]):.1f} 小时，'
        f'实际仅 {r["duration_h"]:.1f} 小时（虚标 {gap:.1f}×）</div>'
        if gap >= 1.6 else ""
    )
    hs = r.get("hotspots") or []
    hotspot_html = ""
    if hs:
        items = "".join(
            f'<span class="chip" style="border-color:#fecaca;color:#b91c1c">{esc(h["ts"])} 起 '
            f'{h["neg"]} 条负向</span>' for h in hs
        )
        sample = esc(hs[0]["samples"][0]) if hs[0].get("samples") else ""
        hotspot_html = (
            f'<div style="margin-top:9px" class="note">卡点定位（负向弹幕最密集的片段）：{items}'
            + (f'　如「{sample}」' if sample else "")
            + "</div>"
        )
    st = r["stat"] or {}
    return f"""
    <div class="card course">
      <div class="head">
        {rk}
        <h3><a href="{esc(r['url'])}" target="_blank" rel="noopener">{esc(r['title'])}</a></h3>
        <div style="text-align:right">
          <div class="total">{r['score']:.0f}<small> / 100</small></div>
          <div style="margin-top:4px">{conf_pill(r['confidence']['level'], r['confidence']['label'])}</div>
        </div>
      </div>
      <div class="note" style="margin-top:6px">
        {esc(r['up'])} · 时长 {r['duration_h']:.1f}h · 发布 {esc(r['pubdate_str'])} ·
        播放 {st.get('view', 0):,} · 评论 {st.get('reply', 0):,} · 弹幕 {st.get('danmaku', 0):,}
      </div>
      <div class="bars">{bars}</div>
      <div class="note">有效文本 <b>{r['text_stat']['effective']}</b> 条
        （剔除无信息文本 {r['text_stat']['short'] + r['text_stat']['spam'] + r['text_stat']['dup']} 条 / 广告 {r['text_stat']['ad']} 条）　·　
        评价证据：清楚 {r['rates']['clarity']['evidence']} · 实用 {r['rates']['practical']['evidence']} · 帮助 {r['rates']['helpful']['evidence']} 句　·　
        负向提及率 清楚 {r['rates']['clarity']['neg_rate']:.2f}% / 实用 {r['rates']['practical']['neg_rate']:.2f}% / 帮助 {r['rates']['helpful']['neg_rate']:.2f}%</div>
      {gap_html}
      {content_block(content.get(r['bvid']))}
      {hotspot_html}
      {''.join(quotes)}
      <div class="chips">{chips}</div>
      {warn}
    </div>"""


def build_html(data: dict, meta: dict | None, content: dict | None = None) -> str:
    vids = {r["bvid"]: r for r in data["videos"]}
    cmap = (content or {}).get("videos") or {}
    dl = data.get("dimension_labels") or {}
    boards = data["boards"]

    # 结论卡：先按课程聚合场景标签，再渲染，避免同一门课重复出四张卡
    grouped: list[dict] = []
    for key in ("overall", "beginner", "cram", "efficient"):
        b = boards.get(key) or {}
        if not b.get("top"):
            continue
        r = vids[b["top"][0]]
        hit = next((g for g in grouped if g["r"]["bvid"] == r["bvid"]), None)
        if hit:
            hit["tags"].append(b["label"])
            continue
        why_key = "practical" if key == "cram" else "clarity"
        metric = (f"{r['score']:.0f}" if key != "efficient"
                  else f"{r['score'] / max(r['duration_h'], 0.3):.0f}")
        grouped.append({
            "r": r, "tags": [b["label"]], "key": key,
            "why": r["reasons"][why_key]["text"],
            "metric": metric,
            "unit": "/100" if key != "efficient" else "分/小时",
        })

    picks = []
    for g in grouped:
        r = g["r"]
        picks.append(f"""
      <div class="card pick">
        <div class="tag">{esc(' · '.join(g['tags']))}</div>
        <div class="name"><a href="{esc(r['url'])}" target="_blank" rel="noopener">{esc(r['title'])}</a></div>
        <div class="big">{g['metric']}<span style="font-size:12px;color:var(--sub);font-weight:400"> {g['unit']}</span></div>
        <div class="why">{esc(g['why'])}</div>
        <div style="margin-top:8px">{conf_pill(r['confidence']['level'], r['confidence']['label'])}</div>
      </div>""")
    # 主榜
    ranked = data["videos"]
    main_cards = "".join(course_card(r, i, dl, cmap) for i, r in enumerate(ranked[:8], 1))

    # 对比表
    rows = "".join(
        f"<tr><td>{i}</td><td>{esc(r['title'][:44])}</td><td class='n'>{r['score']:.0f}</td>"
        f"<td class='n'>{r['scores']['clarity']:.0f}</td><td class='n'>{r['scores']['practical']:.0f}</td>"
        f"<td class='n'>{r['scores']['helpful']:.0f}</td><td class='n'>{r['duration_h']:.1f}h</td>"
        f"<td class='n'>{r['confidence']['effective']}</td>"
        f"<td class='n'>{esc(r['confidence']['label'])}</td></tr>"
        for i, r in enumerate(ranked, 1)
    )

    # 关键词云
    gk = data.get("global_keywords") or []
    if gk:
        mx = max(k["count"] for k in gk)
        mn = min(k["count"] for k in gk)
        cloud = []
        for k in gk[:46]:
            size = 12 + 13 * (math.log(max(k["count"], 1)) - math.log(max(mn, 1))) / max(
                1e-6, math.log(mx) - math.log(mn)
            )
            color = DIM_COLOR.get(k["dim"], "#64748b")
            cloud.append(f'<span title="{k["videos"]} 个视频提及" style="font-size:{size:.0f}px;color:{color}">{esc(k["word"])}</span>')
        cloud_html = '<div class="cloud">' + "".join(cloud) + "</div>"
    else:
        cloud_html = '<div class="note">样本量不足，未生成关键词云</div>'

    # 避雷
    avoid_html = "".join(
        f"""
      <div class="card course">
        <div class="head">
          <h3><a href="https://www.bilibili.com/video/{esc(a['bvid'])}" target="_blank" rel="noopener">{esc(a['title'])}</a></h3>
          <div class="total" style="color:var(--red)">{a['score']:.0f}<small> / 100</small></div>
        </div>
        <div class="note" style="margin-top:4px">{esc(a['up'])} · 最弱维度：{esc(DIM_LABEL.get(a['worst'], a['worst']))} {a['worst_score']:.0f} 分 · 该维度负向提及率 {a.get('neg_rate', 0):.2f}%</div>
        <div class="quote neg">“{esc(a['reason'])}”</div>
        {''.join(f'<div class="warn">{esc(w)}</div>' for w in a['warnings'][:2])}
      </div>"""
        for a in data.get("avoid") or []
    )

    m = meta or {}
    src_scope = (
        f"<b>{m.get('videos', data['count'])}</b> 个视频 / "
        f"<b>{m.get('comments', 0):,}</b> 条评论 / <b>{m.get('danmaku', 0):,}</b> 条弹幕"
        if m
        else f"<b>{data['count']}</b> 个视频"
    )
    kws = "、".join(m.get("keywords") or []) or "—"
    n_cmt = m.get("comments", 0) or 0
    n_vid = m.get("videos", data["count"]) or 1
    is_guest = m.get("guest")
    if is_guest is None:            # 旧批次没有该字段，退回按条数推断
        is_guest = n_cmt < n_vid * 5
    reply_total = sum((v.get("stat") or {}).get("reply") or 0 for v in data["videos"]) or 0
    cov = (n_cmt / reply_total) if reply_total else 0.0
    if is_guest:
        guest_note = (
            f'<li style="color:#b45309"><b>评论通道为游客模式</b>：B 站未登录每个视频仅返回 3 条评论且无法翻页，'
            f'本次共 {n_cmt} 条评论（约占相关视频评论总数的 {cov:.1%}），评价证据主要来自<b>弹幕</b>。'
            f'运行 <code>python login.py</code> 登录后可获得完整评论。</li>'
        )
    else:
        guest_note = (
            f'<li style="color:#15803d"><b>已使用登录账号采集</b>：共 {n_cmt} 条评论'
            f'（占这批视频评论总数 {reply_total} 的 {cov:.1%}）＋ {m.get("danmaku", 0)} 条弹幕。'
            f'Cookie 仅保存在本机配置文件（权限 600），全程未上传。</li>'
        )
    cfg = data["config"]

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>速成网课口碑评测报告</title><style>{CSS}</style></head>
<body><div class="wrap">
<header>
  <h1>速成网课口碑评测报告</h1>
  <div class="meta">
    <span>检索词：<b>{esc(kws)}</b></span>
    <span>样本：{src_scope}</span>
    <span>生成时间：<b>{esc(data.get('generated_at') or m.get('created_at') or '')}</b></span>
  </div>
  <div class="meta" style="margin-top:8px">
    <span><b>50 分 = 本批次中位水平</b>（同批相对分，非绝对质量）</span>
    <span>三维权重 清楚 40% · 实用 30% · 帮助 30%</span>
    <span>{esc(cfg.get('evidence_rule', ''))}</span>
    <span>贝叶斯收缩 k={cfg['prior_k']:.0f}</span>
  </div>
</header>

<h2>一句话结论</h2>
<div class="grid4">{''.join(picks) or '<div class="card note">样本不足，无法给出结论</div>'}</div>

<h2>课程口碑总榜（按综合分）</h2>
<div class="legend">
  <span><i style="background:{DIM_COLOR['clarity']}"></i>讲得清楚</span>
  <span><i style="background:{DIM_COLOR['practical']}"></i>内容实用</span>
  <span><i style="background:{DIM_COLOR['helpful']}"></i>学习有帮助</span>
  <span>总分 = 40% 清楚 + 30% 实用 + 30% 帮助 − 硬性扣分，并按样本量做贝叶斯收缩</span>
</div>
{main_cards}

<h2>横向对比</h2>
<div class="card" style="padding:6px 10px">
<table>
<thead><tr><th>#</th><th>课程</th><th class="n">相对分</th><th class="n">清楚</th><th class="n">实用</th>
<th class="n">帮助</th><th class="n">时长</th><th class="n">有效样本</th><th class="n">置信</th></tr></thead>
<tbody>{rows}</tbody></table>
</div>

<h2>评论区高频词云</h2>
<div class="card">
  <div class="legend">
    <span><i style="background:{DIM_COLOR['clarity']}"></i>讲得清楚</span>
    <span><i style="background:{DIM_COLOR['practical']}"></i>内容实用</span>
    <span><i style="background:{DIM_COLOR['helpful']}"></i>学习有帮助</span>
    <span><i style="background:{DIM_COLOR['outdated']}"></i>时效性</span>
    <span><i style="background:{DIM_COLOR['content']}"></i>中性内容词</span>
    <span style="color:#9aa1ad">字号 ∝ 提及频次</span>
  </div>
  {cloud_html}
</div>

<h2>避雷区（不建议优先投入时间）</h2>
{avoid_html or '<div class="card note">本批次未发现明显低分课程</div>'}

<h2>口径与方法</h2>
<div class="card">
  <h3>1. 数据来源范围</h3>
  <ul class="tight">
    <li><b>平台</b>：B 站（公开 Web 接口，未登录可读）；YouTube 为可选扩展（需官方 API Key）；抖音/小红书无公开接口，不做自动采集。</li>
    <li><b>对象</b>：搜索结果中标题/简介含「速成/期末/突击/零基础/一小时」等速成语义标签、时长 3 分钟 ~ 12 小时的视频。</li>
    <li><b>文本</b>：一级评论（热度序 + 时间序各半，兼顾代表性与最新口碑）+ 楼中楼（仅热评，最多 20 条/楼）+ 多 P 弹幕（最多 6 P）。</li>
    <li><b>不采集</b>：用户昵称以外的个人信息（UID 一律哈希脱敏）、充电/付费内容、需登录才能看的数据。</li>
    {guest_note}
  </ul>
  <h3 style="margin-top:14px">2. 关键词判定依据（五道闸，全过才算）</h3>
  <ul class="tight">
    <li><b>频次</b>：出现 ≥ 8 次（有效样本 &lt; 120 条时降为 5 次）。</li>
    <li><b>词频占比</b>：占该视频全部有效词数 ≥ 0.15%。</li>
    <li><b>独立性</b>：至少 3 个不同用户/独立表述提及（防单人刷屏）。</li>
    <li><b>形态</b>：2–8 字中文，非停用词、非纯数字/符号；英文词须在学科白名单内（verilog / fpga / tcp…）。</li>
    <li><b>可归因</b>：包含该词的句子必须在某个维度上命中评价词典，否则只算「中性内容词」，不进入评价性结论。</li>
  </ul>
  <h3 style="margin-top:14px">3. 课程质量评价标准</h3>
  <ul class="tight">
    <li><b>讲得清楚（40%）</b>：条理/推导/语速/板书类正向提及 vs「听不懂/太快/跳步/念PPT」类负向提及。</li>
    <li><b>内容实用（30%）</b>：真题/考点/模板/干货类提及，叠加弹幕触发密度（条/分钟）作为信息密度代理。</li>
    <li><b>学习有帮助（30%）</b>：「过了/及格/上岸/终于懂了」等<b>结果性证据</b>权重 ×1.5，叠加点赞率、投币/点赞比、收藏率、完结提及率。</li>
    <li><b>硬性扣分</b>：广告引流占比 &gt; 3% 最高 −14；「过时/版本旧」提及最高 −8；<b>标题时长虚标</b>（宣称 4 小时实际 57 分钟）最高 −6。</li>
    <li><b>置信度</b>：有效样本 ≥250 高 / ≥80 中 / 其余低；刷屏率 &gt;35%、广告率 &gt;10%、发布超 4 年各降一级。<b>低置信度不进首选推荐。</b></li>
  </ul>
  <h3 style="margin-top:14px">4. 已知局限</h3>
  <ul class="tight">
    <li>评论口碑存在「幸存者偏差」：看完并满意的人更愿意留言，分数应作<b>相对排序</b>而非绝对质量。</li>
    <li>新发布视频样本少，已用贝叶斯收缩向同批次均值回归，但仍可能低估或高估。</li>
    <li>词典为规则驱动，反讽（「讲得真好，我挂科了」）识别能力有限，此类句子可能被误判为正向。</li>
    <li>结论仅反映<b>该视频评论区</b>的观点，不代表课程整体或讲者全部作品。</li>
  </ul>
</div>

<footer>
  本报告由 video-course-miner 自动生成 · 仅使用公开可访问数据、限速 1 req/s，不含任何个人信息 ·
  分数为相对参考值，请结合自身基础与教材版本判断 · 采集时间 {esc(data.get('generated_at') or '')}
</footer>
</div></body></html>"""


def build_md(data: dict, meta: dict | None, content: dict | None = None) -> str:
    vids = {r["bvid"]: r for r in data["videos"]}
    lines = ["# 速成网课口碑评测报告", ""]
    m = meta or {}
    if m:
        lines.append(
            f"样本：{m.get('videos', 0)} 个视频 / {m.get('comments', 0):,} 条评论 / "
            f"{m.get('danmaku', 0):,} 条弹幕　检索词：{'、'.join(m.get('keywords') or [])}"
        )
        lines.append("")
    lines.append("## 结论")
    for key, label in (("overall", "综合最佳"), ("beginner", "零基础首选"),
                       ("cram", "考前突击"), ("efficient", "单位时间最划算")):
        b = data["boards"].get(key) or {}
        if not b.get("top"):
            continue
        r = vids[b["top"][0]]
        lines.append(
            f"- **{label}**：{r['title']}（{r['up']}，{r['duration_h']:.1f}h）　"
            f"相对分 {r['score']:.0f}，清楚 {r['scores']['clarity']:.0f} / 实用 "
            f"{r['scores']['practical']:.0f} / 帮助 {r['scores']['helpful']:.0f}，"
            f"置信度 {r['confidence']['label']}　{r['url']}"
        )
    cmap = (content or {}).get("videos") or {}
    if cmap:
        lines += ["", "## 课程内容（据字幕自动提取）", ""]
        for i, r in enumerate(data["videos"][:6], 1):
            c = cmap.get(r["bvid"])
            if not c:
                continue
            st, pt = c.get("style") or {}, c.get("points") or {}
            outline = " → ".join(o["part"] for o in (c.get("outline") or [])[:5] if not o.get("thin"))
            cov = pt.get("group_coverage")
            lines.append(
                f"**{i}. {r['title'][:34]}**　{c.get('subtitle_pages', 0)}P / "
                f"{c.get('subtitle_minutes', 0):.0f} 分钟 / {c.get('subtitle_chars', 0):,} 字字幕"
            )
            lines.append(f"- 章节：{outline or '—'}")
            lines.append(
                f"- 讲法：语速{st.get('speed', '—')}（{st.get('chars_per_min', 0)} 字/分）· "
                f"例题 {st.get('例题密度', 0)}/千字 · 口语冗余 {st.get('口语冗余', 0)}%"
            )
            if pt.get("core_terms"):
                lines.append(f"- 考点：{'、'.join(pt['core_terms'])}"
                             + (f"（覆盖 {cov:.0%}）" if cov is not None else ""))
            if pt.get("missing_groups"):
                lines.append(f"- 未涉及：{'、'.join(pt['missing_groups'])}")
            if st.get("flags"):
                lines.append(f"- 注意：{'；'.join(st['flags'])}")
            lines.append("")

    lines += ["", "## 总榜", "", "| # | 课程 | 相对分 | 清楚 | 实用 | 帮助 | 时长 | 置信 |", "|---|---|---|---|---|---|---|---|"]
    for i, r in enumerate(data["videos"], 1):
        lines.append(
            f"| {i} | {r['title'][:38]} | {r['score']:.0f} | {r['scores']['clarity']:.0f} | "
            f"{r['scores']['practical']:.0f} | {r['scores']['helpful']:.0f} | {r['duration_h']:.1f}h | "
            f"{r['confidence']['label']} |"
        )
    if data.get("avoid"):
        lines += ["", "## 避雷", ""]
        for a in data["avoid"]:
            lines.append(f"- {a['title']}（{a['score']:.0f} 分）：{a['reason']}")
    lines += ["", "> 数据来源：B 站公开接口的评论与弹幕；分数为相对参考值，"
                  "已剔除刷屏/广告文本并按样本量做贝叶斯收缩。"]
    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="ranking.json → HTML + Markdown 报告")
    ap.add_argument("--in", dest="inp", required=True)
    ap.add_argument("--meta", default=None, help="meta.json 路径（可选，用于补充样本口径）")
    ap.add_argument("--outdir", required=True)
    ap.add_argument("--name", default="report")
    ap.add_argument("--content", default=None,
                    help="content.json 路径（默认读取输入文件同目录）")
    args = ap.parse_args()

    data = json.loads(Path(args.inp).read_text(encoding="utf-8"))
    meta = json.loads(Path(args.meta).read_text(encoding="utf-8")) if args.meta else None
    content = None
    cpath = Path(args.content) if args.content else Path(args.inp).parent / "content.json"
    if cpath.exists():
        try:
            content = json.loads(cpath.read_text(encoding="utf-8"))
        except Exception as e:
            print(f"内容总结读取失败（忽略）：{e}", file=sys.stderr)
    out = Path(args.outdir)
    out.mkdir(parents=True, exist_ok=True)

    html_path = out / f"{args.name}.html"
    md_path = out / f"{args.name}.md"
    html_path.write_text(build_html(data, meta, content), encoding="utf-8")
    md_path.write_text(build_md(data, meta, content), encoding="utf-8")
    print(f"报告已生成：\n  {html_path}\n  {md_path}")


if __name__ == "__main__":
    main()
