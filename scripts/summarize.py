#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""课程内容总结：从字幕 + 分P + 简介里还原「这门课到底讲了什么、怎么讲」。

与 score.py 的分工：
  * score.py 回答「学员觉得怎么样」（主观口碑，来自评论/弹幕）
  * summarize.py 回答「课里实际有什么」（客观内容，来自字幕）

两者交叉验证：口碑好但内容空（课时短、无例题）→ 标题党；
内容扎实但口碑差（语速快、跳步）→ 需要配合教材自学。

产出 content.json：
  outline          分P章节（标题 / 时长 / 字幕量 / 开场句）
  points           知识点：学科词典命中的「核心考点」+ 自动发现的高频术语
  key_sentences    关键句（题型、公式、易错点、步骤）
  style            讲法特征：例题密度、推导密度、口语冗余、是否有明确章节
  coverage         该课覆盖了学科知识图谱的哪些部分、缺哪些

用法：
    python summarize.py --in ./data/run1 --out ./data/run1/content.json
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import jieba  # noqa: E402

LEX_PATH = Path(__file__).resolve().parent.parent / "references" / "lexicon.json"

# 关键句识别：这些标记后面通常跟着真正的知识内容
KEY_PATTERNS = [
    (r"题型|这道题|例题|练习题|考题|考点|必考|重点", "题型/考点"),
    (r"注意|易错|别搞错|容易错|坑|误区|特别提醒", "易错点"),
    (r"公式|定理|定律|性质|定义|规则|口诀|结论", "定义/公式"),
    (r"第一步|第二步|首先|接着|然后我们|最后|步骤", "解题步骤"),
    (r"化简|推导|代入|计算|转换|画出|列出", "操作方法"),
]

# 只收真正的口水词。「我们/可以/所以/然后」是正常讲课连接词，计入会把所有课都判成冗余
FILLER = ["嗯", "呃", "啊这", "那个那个", "就是说", "然后呢", "对吧", "是不是",
          "这个这个", "怎么说呢", "反正吧", "你懂吧", "对不对"]

STOP = set("""
的 了 是 在 我 有 和 就 不 人 都 一 一个 上 也 很 到 说 要 去 你 会 着 没有 看 好 自己 这
那 他 她 它 我们 你们 他们 什么 怎么 为什么 因为 所以 但是 如果 然后 现在 时候 东西 问题
这个 那个 这样 那样 这些 那些 一下 一直 一样 一些 大家 同学 老师 今天 下面 接下来 首先
其次 最后 然后 咱们 那么 其实 应该 可能 需要 知道 觉得 感觉 可以 还是 已经 起来 出来 进去
""".split())

# 学科知识图谱（可扩展）：用于判断「覆盖了哪些考点、缺哪些」
KNOWLEDGE_MAP = {
    "数字电路": [
        ("数制与编码", ["进制", "二进制", "十进制", "十六进制", "BCD", "编码", "补码", "反码"]),
        ("逻辑代数基础", ["逻辑代数", "布尔", "真值表", "逻辑函数", "与或非", "德摩根", "最小项", "最大项"]),
        ("逻辑门电路", ["逻辑门", "与门", "或门", "非门", "与非门", "或非门", "异或", "TTL", "CMOS", "MOS"]),
        ("逻辑函数化简", ["化简", "卡诺图", "公式法", "无关项", "约束项"]),
        ("组合逻辑电路", ["组合逻辑", "编码器", "译码器", "数据选择器", "多路选择", "加法器", "比较器", "竞争冒险"]),
        ("触发器", ["触发器", "RS触发器", "JK触发器", "D触发器", "T触发器", "锁存器", "边沿触发"]),
        ("时序逻辑电路", ["时序逻辑", "状态图", "状态表", "状态方程", "计数器", "寄存器", "移位寄存器", "同步", "异步"]),
        ("脉冲与整形", ["555", "定时器", "单稳态", "多谐振荡", "施密特"]),
        ("存储与可编程器件", ["存储器", "RAM", "ROM", "FPGA", "CPLD", "PLD"]),
        ("A/D 与 D/A", ["A/D", "D/A", "数模转换", "模数转换", "ADC", "DAC", "采样"]),
        ("Verilog / HDL", ["verilog", "vhdl", "hdl", "always", "assign", "module", "testbench"]),
    ],
}


def load_lexicon() -> dict:
    try:
        return json.loads(LEX_PATH.read_text(encoding="utf-8"))
    except Exception:
        return {}


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"[。！？!?；;\n]", text)
    return [p.strip() for p in parts if len(p.strip()) >= 6]


def detect_domain(text: str) -> str | None:
    """粗判学科，用于选知识图谱。"""
    best, best_n = None, 0
    for dom, groups in KNOWLEDGE_MAP.items():
        n = sum(1 for _, terms in groups for t in terms if t.lower() in text.lower())
        if n > best_n:
            best, best_n = dom, n
    return best if best_n >= 3 else None


def analyze_style(text: str, minutes: float, cover_min: float | None = None) -> dict:
    """讲法特征：都是可核验的密度指标，不依赖主观判断。"""
    n = max(1, len(text))
    per_k = 1000.0 / n
    filler = sum(text.count(f) for f in FILLER)
    counts = {
        "例题密度": len(re.findall(r"题|例题|练习", text)) * per_k,
        "推导密度": len(re.findall(r"所以|因此|推导|代入|化简|计算", text)) * per_k,
        "口语冗余": filler / n * 100,   # 口水词字数占全文字数比
        "章节提示": len(re.findall(r"第一课|第二课|接下来|下面我们|我们来看|这一节", text)),
    }
    # 语速必须用「字幕实际覆盖的时长」：AI 字幕常只覆盖部分片段，
    # 若用分P 总时长做分母，会把漏转写误判成「语速慢」
    denom = cover_min if (cover_min and cover_min > 1) else minutes
    chars_per_min = len(text) / denom if denom > 0 else 0
    speed = "快" if chars_per_min > 330 else ("慢" if chars_per_min < 130 else "适中")
    flags = []
    if counts["例题密度"] < 2:
        flags.append("例题少，偏概念串讲")
    if counts["口语冗余"] > 5.0:      # AI 字幕会把「呃/然后/这个」全部转写，阈值需放宽
        flags.append("口头语多，讲解不够精炼")
    if counts["章节提示"] <= 1:
        flags.append("章节结构不明显，需自行记笔记")
    if chars_per_min > 340:
        flags.append("语速偏快，跟听吃力")
    return {
        "chars": len(text),
        "chars_per_min": round(chars_per_min, 1),
        "cover_minutes": round(denom, 1),
        "speed": speed,
        **{k: round(v, 2) for k, v in counts.items()},
        "flags": flags,
    }


def extract_points(text: str, topn: int = 24) -> dict:
    """知识点 = 学科词典命中（核心考点）+ 自动高频术语（该课自己的重点）。"""
    dom = detect_domain(text)
    core, covered = [], []
    if dom:
        for group, terms in KNOWLEDGE_MAP[dom]:
            hit = [t for t in terms if t.lower() in text.lower()]
            if hit:
                covered.append({"group": group, "terms": hit, "hits": len(hit)})
                core.extend(hit)
    total_groups = len(KNOWLEDGE_MAP[dom]) if dom else 0

    words = [w for w in jieba.cut(text) if 2 <= len(w) <= 8
             and w not in STOP and not w.isdigit() and re.match(r"^[\u4e00-\u9fa5A-Za-z]+$", w)]
    freq = Counter(words)
    core_set = {c.lower() for c in core}
    auto = [
        {"term": w, "n": c}
        for w, c in freq.most_common(topn * 3)
        if c >= 3 and w.lower() not in core_set
    ][:topn]

    return {
        "domain": dom,
        "core_terms": core,
        "auto_terms": auto,
        "covered_groups": covered,
        # 注意：覆盖率只统计「已抓到的字幕」。若 partial=True，缺失分组不代表课程没讲
        "group_coverage": round(len(covered) / total_groups, 2) if total_groups else None,
        "missing_groups": [
            g for g, ts in (KNOWLEDGE_MAP.get(dom) or [])
            if not any(t.lower() in text.lower() for t in ts)
        ],
    }


def extract_key_sentences(text: str, limit: int = 14) -> list[dict]:
    out, seen = [], set()
    for s in split_sentences(text):
        for pat, kind in KEY_PATTERNS:
            if re.search(pat, s):
                key = s[:24]
                if key in seen or len(s) > 90:
                    continue
                seen.add(key)
                out.append({"kind": kind, "text": s[:110]})
                break
        if len(out) >= limit:
            break
    return out


def summarize_video(rec: dict) -> dict | None:
    subs = rec.get("subtitles") or []
    if not subs:
        return None
    pages = rec.get("pages") or []
    dur_map = {p.get("page"): p.get("duration") or 0 for p in pages}

    full = "".join(s.get("text") or "" for s in subs)
    total_min = sum((dur_map.get(s.get("page")) or 0) for s in subs) / 60 or \
                (rec.get("duration") or 0) / 60
    # 各 P 字幕实际覆盖的时长（秒）→ 分钟
    cover_min = sum(len(s.get("text") or "") for s in subs) and 0.0
    for s in subs:
        n_chars = len(s.get("text") or "")
        psec = dur_map.get(s.get("page")) or 0
        # AI 字幕覆盖率≈字数/该P时长所应有的字数；取 min 防止高估
        if psec:
            cover_min += min(psec, n_chars / 4.2) / 60
    cover_min = cover_min or total_min

    outline = []
    for s in subs:
        mins = (dur_map.get(s.get("page")) or 0) / 60
        opening = next(iter(split_sentences(s.get("text") or "")), "")[:70]
        outline.append({
            "page": s.get("page"),
            "part": (s.get("part") or "").strip() or f"第 {s.get('page')} P",
            "minutes": round(mins, 1),
            "chars": s.get("chars") or len(s.get("text") or ""),
            "opening": opening,
            # 分P 极短（<60s）通常是导流/试看片段，不是真正内容
            "thin": mins < 1.0,
        })

    return {
        "bvid": rec.get("bvid"),
        "title": rec.get("title"),
        "up": rec.get("up") or (rec.get("owner") or {}).get("name"),
        "desc": (rec.get("desc") or "")[:400],
        "pages": len(pages),
        "subtitle_pages": len(subs),
        "partial": len(subs) < len(pages),
        "subtitle_minutes": round(total_min, 1),
        "subtitle_chars": len(full),
        "subtitle_is_ai": all(bool(s.get("is_ai")) for s in subs),
        "outline": outline,
        "style": analyze_style(full, total_min, cover_min),
        "points": extract_points(full),
        "key_sentences": extract_key_sentences(full),
        # 保留前 1200 字，便于人工/大模型复核
        "head_text": full[:1200],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="从字幕生成课程内容总结")
    ap.add_argument("--in", dest="indir", required=True, help="采集输出目录")
    ap.add_argument("--out", default=None, help="默认 <indir>/content.json")
    args = ap.parse_args()

    d = Path(args.indir)
    ds = d / "dataset.jsonl"
    if not ds.exists():
        sys.exit(f"找不到 {ds}")
    rows = [json.loads(l) for l in ds.read_text(encoding="utf-8").splitlines() if l.strip()]

    out, skipped = {}, []
    for r in rows:
        s = summarize_video(r)
        if s:
            out[r["bvid"]] = s
        else:
            skipped.append(r["bvid"])

    dest = Path(args.out) if args.out else d / "content.json"
    dest.write_text(json.dumps({"videos": out, "skipped": skipped}, ensure_ascii=False, indent=2),
                    encoding="utf-8")

    print(f"内容总结：{len(out)}/{len(rows)} 门课有字幕")
    for bvid, s in out.items():
        st = s["style"]
        cov = s["points"]["group_coverage"]
        print(f"  {bvid} {s['title'][:26]}")
        print(f"     {s['subtitle_pages']}P / {s['subtitle_minutes']:.0f}分钟 / {s['subtitle_chars']}字"
              f" / 语速{st['speed']}({st['chars_per_min']}字每分) / 考点覆盖"
              f"{'—' if cov is None else f'{cov:.0%}'}")
        if st["flags"]:
            print(f"     ⚑ {'；'.join(st['flags'])}")
    if skipped:
        print(f"  无字幕（无法总结）：{', '.join(skipped)}")
    print(f"→ {dest}")


if __name__ == "__main__":
    main()
