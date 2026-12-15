# -*- coding: utf-8 -*-
"""分析层：文本清洗 → 水军/广告过滤 → 句子级三维归因 → 关键词判定 → 证据抽取。

输入：dataset.jsonl（collect.py 产出）
输出：analysis.json

核心规则（与 references/methodology.md 第 3 节一一对应）：
1. 一条文本先判「是否有效」（水军/广告/纯符号 → 剔除并计数，不参与评分）
2. 有效文本按标点切成句子单元，逐句在四个维度上匹配词典，命中最多者即为该句维度
3. 命中处前 4 字若有否定词 → 极性翻转；有程度副词 → 权重 ×1.35
4. 命中考/过/及格等「结果性模式」的句子，强制归入 helpful 且权重 ×1.5（结果证据优先）
5. 关键词须同时过：频次、词频占比、独立用户数、长度、停用词五道闸
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

import jieba

jieba.setLogLevel(20)

HERE = Path(__file__).resolve().parent
LEX_PATH = HERE.parent / "references" / "lexicon.json"

EMOJI_RE = re.compile(r"\[[^\[\]]{1,14}\]")
URL_RE = re.compile(r"(https?://\S+|www\.\S+)")
AT_RE = re.compile(r"@[\w\u4e00-\u9fa5_-]{1,20}")
TOPIC_RE = re.compile(r"#([^#]{1,20})#")
REPEAT_RE = re.compile(r"(.)\1{3,}")
SPLIT_RE = re.compile(r"[。！？!?；;~…\n\r]+")
SUB_SPLIT_RE = re.compile(r"[，,、：:]+")
NON_WORD_RE = re.compile(r"^[\W\d_]+$")
LATIN_RE = re.compile(r"^[a-zA-Z0-9_+\-#.]+$")

DEFAULT_CFG = {
    "min_count_small": 5,      # 小样本(<120句)下的最小出现次数
    "min_count": 8,            # 常规最小出现次数
    "min_tf_ratio": 0.0015,    # 词频占比下限
    "min_users": 3,            # 独立用户/独立表述数下限（防单人刷屏）
    "max_kw_len": 8,           # 关键词最大长度（中文）
    "top_k": 14,               # 每个视频输出的关键词数
}


# ---------------------------------------------------------------- 清洗与切分
def clean_text(s: str) -> str:
    s = s or ""
    s = URL_RE.sub(" ", s)
    s = AT_RE.sub(" ", s)
    s = TOPIC_RE.sub(r"\1", s)
    s = EMOJI_RE.sub(" ", s)          # [doge] 这类表情
    s = REPEAT_RE.sub(r"\1", s)       # 哈哈哈哈 → 哈
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def split_units(text: str) -> list[str]:
    """按强标点切句；过长再按弱标点二次切分，保证每个单元足够短、可作证据引用。"""
    out, seen = [], set()
    for raw in SPLIT_RE.split(text):
        raw = raw.strip(" ，,、~")
        if len(raw) < 4:
            continue
        if len(raw) <= 45:
            parts = [raw]
        else:
            parts, buf = [], ""
            for seg in SUB_SPLIT_RE.split(raw):
                if len(buf) + len(seg) <= 45:
                    buf = f"{buf}，{seg}" if buf else seg
                else:
                    if buf:
                        parts.append(buf)
                    buf = seg
            if buf:
                parts.append(buf)
        for p in parts:
            p = p.strip(" ，,、")
            key = hashlib.md5(p.encode()).hexdigest()
            if len(p) >= 4 and key not in seen:
                seen.add(key)
                out.append(p)
    return out


class Lexicon:
    def __init__(self, path=LEX_PATH):
        self.raw = json.loads(Path(path).read_text(encoding="utf-8"))
        self.dims = list(self.raw["dimensions"].keys())
        # 词典既支持纯文本子串，也支持 re: 前缀的正则（用于排除「没用过的」这类假阳性）
        self.patterns = {
            d: {
                "pos": [(self._compile(p), 1.0) for p in self.raw["dimensions"][d].get("positive", [])],
                "neg": [(self._compile(p), -1.0) for p in self.raw["dimensions"][d].get("negative", [])],
            }
            for d in self.dims
        }
        self.stopwords = set(self.raw["stopwords"])
        self.whitelist = {w.lower() for w in self.raw["whitelist_terms"]}
        self.seeds = {d: set(v) for d, v in self.raw["keyword_seeds"].items()}
        self.spam_res = [re.compile(p) for p in self.raw["spam_patterns"]]
        self.spam_loose = re.compile(self.raw["spam_regex_loose"])
        self.ad_res = [re.compile(p) for p in self.raw["ad_patterns"]]
        self.result_res = [re.compile(p) for p in self.raw["result_patterns"]]
        self.negations = self.raw["negation_prefixes"]
        self.intensifiers = self.raw["intensifiers"]

    @staticmethod
    def _compile(p: str):
        return re.compile(p[3:] if p.startswith("re:") else re.escape(p))

    def is_spam(self, t: str) -> bool:
        if len(t) < 3 or NON_WORD_RE.match(t):
            return True
        return any(r.search(t) for r in self.spam_res)

    def is_ad(self, t: str) -> bool:
        return any(r.search(t) for r in self.ad_res)

    def is_result(self, t: str) -> bool:
        return any(r.search(t) for r in self.result_res)


CLAUSE_CUT = "，,。、！？!?；;：:～~ "


def _flip_if_negated(text: str, start: int, weight: float, lex: Lexicon) -> float:
    """否定与程度词只在同一小句内生效，绝不跨越标点。

    反例：'听不懂，太快了' —— 若跨逗号取前文，'太快' 会被 '不' 误翻转成正向。
    """
    pre = text[max(0, start - 4):start]
    cut = -1
    for i, ch in enumerate(pre):
        if ch in CLAUSE_CUT:
            cut = i
    pre = pre[cut + 1:]
    w = weight
    if any(n in pre for n in lex.negations):
        w = -w * 0.8          # 否定 → 反向且衰减（"不难懂"不如"讲得清楚"有力）
    if any(i in pre for i in lex.intensifiers):
        w *= 1.35
    return w


def classify_unit(text: str, lex: Lexicon) -> dict:
    """→ {dim, polarity, weight, is_result}；无法归因时 dim=None。"""
    per_dim: dict[str, float] = {}
    spans: dict[str, list[tuple[int, int]]] = defaultdict(list)

    for dim in lex.dims:
        total = 0.0
        for pol_key in ("pos", "neg"):
            for pat, sign in lex.patterns[dim][pol_key]:
                for m in pat.finditer(text):
                    idx, end = m.start(), m.end()
                    if end <= idx:
                        continue
                    if any(not (end <= s or idx >= e) for s, e in spans[dim]):
                        continue        # 该片段已被更长模式占用，避免重复计权
                    spans[dim].append((idx, end))
                    total += _flip_if_negated(text, idx, sign, lex)
        if total != 0:
            per_dim[dim] = total

    is_result = lex.is_result(text)
    if is_result:
        per_dim["helpful"] = per_dim.get("helpful", 0) + 1.5 * (
            1 if "helpful" not in per_dim or per_dim["helpful"] >= 0 else -1
        )

    if not per_dim:
        return {"dim": None, "polarity": 0, "weight": 0.0, "is_result": is_result}

    dim = max(per_dim, key=lambda d: abs(per_dim[d]))
    w = per_dim[dim]
    return {
        "dim": dim,
        "polarity": 1 if w > 0 else -1,
        "weight": abs(w),
        "is_result": is_result,
    }


# ---------------------------------------------------------------- 主流程
def load_dataset(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def video_units(rec: dict, lex: Lexicon) -> tuple[list[dict], dict]:
    """把评论与弹幕统一成句子单元，同时统计噪声。"""
    units: list[dict] = []
    stat = {"comments": 0, "subs": 0, "danmaku_raw": 0, "spam": 0, "ad": 0,
            "dup": 0, "short": 0}
    dm_seen: Counter = Counter()
    total_raw = 0

    for c in rec.get("comments") or []:
        msg = clean_text(c.get("msg", ""))
        if not msg:
            continue
        stat["comments" if not c.get("is_sub") else "subs"] += 1
        lw = 1.0 + math.log10(1 + max(c.get("like") or 0, 0))
        base = 1.0 if not c.get("is_sub") else 0.7
        for s in split_units(msg):
            total_raw += 1
            if lex.is_spam(s):
                stat["spam"] += 1
                continue
            if lex.is_ad(s):
                stat["ad"] += 1
                continue
            units.append(
                {"text": s, "kind": "comment", "likes": c.get("like") or 0,
                 "uid": c.get("uid"), "lw": lw * base}
            )

    for d in rec.get("danmaku") or []:
        msg = clean_text(d.get("text", ""))
        if not msg:
            continue
        stat["danmaku_raw"] += 1
        total_raw += 1
        if len(msg) < 3:
            stat["short"] += 1
            continue
        if lex.is_spam(msg):
            stat["spam"] += 1
            continue
        if lex.is_ad(msg):
            stat["ad"] += 1
            continue
        # 弹幕刷屏治理：同一文本最多计 8 次；用户维度用 XML 里的 uid crc32 判独立
        dm_seen[msg] += 1
        if dm_seen[msg] > 8:
            stat["dup"] += 1
            continue
        uid = d.get("uid") or f"dm:{hashlib.md5(msg.encode()).hexdigest()[:8]}"
        units.append({"text": msg, "kind": "danmaku", "likes": 0,
                      "uid": f"dm{uid}", "lw": 0.8, "t": d.get("t", 0)})

    stat["total_raw"] = total_raw
    stat["effective"] = len(units)
    # 刷屏率只统计「模式化无效文本 + 重复刷屏」，不把过短弹幕算进来
    stat["spam_ratio"] = round((stat["spam"] + stat["dup"]) / total_raw, 4) if total_raw else 0.0
    stat["ad_ratio"] = round(stat["ad"] / total_raw, 4) if total_raw else 0.0
    stat["dup_ratio"] = round(stat["dup"] / total_raw, 4) if total_raw else 0.0
    return units, stat


def analyze_video(rec: dict, lex: Lexicon, df: Counter, n_videos: int, cfg: dict) -> dict:
    units, ts = video_units(rec, lex)

    # --- 三维统计 ---
    dim_stats = {d: {"pos": 0.0, "neg": 0.0, "n": 0} for d in lex.dims}
    evidence: dict[str, dict[str, list]] = {d: {"positive": [], "negative": []} for d in lex.dims}
    result_hits = 0
    for u in units:
        c = classify_unit(u["text"], lex)
        u["cls"] = c
        if c["is_result"]:
            result_hits += 1
        if not c["dim"]:
            continue
        w = c["weight"] * u["lw"]
        key = "pos" if c["polarity"] > 0 else "neg"
        dim_stats[c["dim"]][key] += w
        dim_stats[c["dim"]]["n"] += 1
        evidence[c["dim"]]["positive" if c["polarity"] > 0 else "negative"].append(
            {
                "text": u["text"][:80],
                "score": round(w * (1 + math.log10(1 + u["likes"])), 2),
                "likes": u["likes"],
                "kind": u["kind"],
            }
        )

    # --- 卡点定位：负向弹幕按 60 秒分桶，找出「听不懂/太快」最密集的片段 ---
    buckets: dict[int, dict] = defaultdict(lambda: {"neg": 0, "all": 0, "samples": []})
    for u in units:
        if u["kind"] != "danmaku":
            continue
        b = int((u.get("t") or 0) // 60)
        buckets[b]["all"] += 1
        c = u.get("cls") or {}
        if c.get("dim") and c.get("polarity", 0) < 0:
            buckets[b]["neg"] += 1
            if len(buckets[b]["samples"]) < 3:
                buckets[b]["samples"].append(u["text"][:36])
    hotspots = [
        {"minute": k, "neg": v["neg"], "all": v["all"],
         "ratio": round(v["neg"] / max(v["all"], 1), 3), "samples": v["samples"]}
        for k, v in buckets.items()
        if v["neg"] >= 3 and v["neg"] / max(v["all"], 1) > 0.04
    ]
    hotspots = sorted(hotspots, key=lambda x: -x["neg"])[:3]
    for h in hotspots:
        h["ts"] = f"{h['minute'] // 60:02d}:{h['minute'] % 60:02d}"

    for d in lex.dims:
        for pol in ("positive", "negative"):
            arr = sorted(evidence[d][pol], key=lambda x: -x["score"])
            kept, seen = [], set()
            for e in arr:
                k = e["text"][:24]
                if k in seen:
                    continue
                seen.add(k)
                kept.append(e)
                if len(kept) >= 3:
                    break
            evidence[d][pol] = kept

    dims = {}
    for d in lex.dims:
        s = dim_stats[d]
        denom = s["pos"] + s["neg"]
        dims[d] = {
            "pos": round(s["pos"], 2),
            "neg": round(s["neg"], 2),
            "n": s["n"],
            "net": round((s["pos"] - s["neg"]) / (denom + 1e-6), 4) if denom else 0.0,
        }

    # --- 关键词 ---
    tokens: Counter = Counter()
    tok_users: dict[str, set] = defaultdict(set)
    tok_units: dict[str, list[int]] = defaultdict(list)
    total_tokens = 0
    for i, u in enumerate(units):
        for w in jieba.lcut(u["text"]):
            w = w.strip()
            if not valid_token(w, lex):
                continue
            tokens[w] += 1
            tok_users[w].add(u["uid"])
            tok_units[w].append(i)
            total_tokens += 1

    min_count = cfg["min_count_small"] if ts["effective"] < 120 else cfg["min_count"]
    kws = []
    for w, cnt in tokens.items():
        if cnt < min_count:
            continue
        tf_ratio = cnt / max(total_tokens, 1)
        if tf_ratio < cfg["min_tf_ratio"]:
            continue
        users = len(tok_users[w])
        if users < cfg["min_users"]:
            continue
        idf = math.log((n_videos + 1) / (1 + df.get(w, 1))) + 1.0
        # 维度归因：先看词本身是否种子词，再用包含该词句子的归因结果投票
        seed_dim = None
        for d, seeds in lex.seeds.items():
            if w in seeds:
                seed_dim = "negative" if d == "negative" else d
                break
        votes: Counter = Counter()
        pol_sum = 0.0
        ev = []
        for idx in tok_units[w]:
            u = units[idx]
            c = u["cls"]
            if c["dim"]:
                votes[c["dim"]] += c["weight"]
                pol_sum += c["weight"] * c["polarity"]
            if len(ev) < 6 and c["dim"]:
                ev.append((c["weight"] * (1 + math.log10(1 + u["likes"])), u["text"][:80], u["likes"], u["kind"]))
        dim = seed_dim or (votes.most_common(1)[0][0] if votes and votes.most_common(1)[0][1] >= 1.5 else "content")
        polarity = 0
        if pol_sum > 0.5:
            polarity = 1
        elif pol_sum < -0.5:
            polarity = -1
        ev.sort(key=lambda x: -x[0])
        kws.append(
            {
                "word": w,
                "count": cnt,
                "users": users,
                "tf_ratio": round(tf_ratio, 6),
                "idf": round(idf, 3),
                "score": round((tf_ratio ** 0.6) * idf * math.log(1 + users), 4),
                "dim": dim,
                "polarity": polarity,
                "evidence": [{"text": e[1], "likes": e[2], "kind": e[3]} for e in ev[:2]],
            }
        )
    kws.sort(key=lambda x: -x["score"])
    kws = kws[: cfg["top_k"]]

    # --- 互动信号 ---
    st = rec.get("stat") or {}
    view = max(st.get("view") or 0, 1)
    dur = max(rec.get("duration") or 0, 1)
    pub = rec.get("pubdate") or 0
    freshness = max(0.0, (time.time() - pub) / 31557600) if pub else 5.0
    completion_words = re.compile(r"(看完|一口气|全看完|刷完|追完|完结)")
    completion = sum(1 for u in units if completion_words.search(u["text"]))
    # 标题宣称时长 vs 实际时长（速成课的典型标题党手法：标题写"4 小时"，实际 57 分钟）
    title = rec.get("title") or ""
    claim = 0.0
    for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(小时|h|H|分钟|min)", title):
        n = float(num)
        claim = max(claim, n if unit in ("小时", "h", "H") else n / 60)
    actual_h = dur / 3600
    gap = round(claim / actual_h, 2) if (claim > 0.3 and actual_h > 0.05) else 0.0

    signals = {
        "like_rate": round((st.get("like") or 0) / view, 4),
        "coin_like": round((st.get("coin") or 0) / max(st.get("like") or 1, 1), 4),
        "fav_rate": round((st.get("favorite") or 0) / view, 4),
        "reply_rate": round((st.get("reply") or 0) / view * 1000, 2),
        "dm_per_min": round((st.get("danmaku") or 0) / (dur / 60), 1),
        "freshness_years": round(freshness, 2),
        "result_hits": result_hits,
        "result_ratio": round(result_hits / max(ts["effective"], 1), 4),
        "completion_ratio": round(completion / max(ts["effective"], 1), 4),
        "effective": ts["effective"],
        "claimed_hours": round(claim, 2),
        "duration_gap": gap,
    }

    return {
        "bvid": rec.get("bvid"),
        "query": rec.get("query"),
        "title": rec.get("title"),
        "up": rec.get("up"),
        "url": rec.get("url"),
        "duration": rec.get("duration"),
        "duration_h": round((rec.get("duration") or 0) / 3600, 2),
        "pubdate_str": rec.get("pubdate_str"),
        "tname": rec.get("tname"),
        "stat": st,
        "text_stat": ts,
        "dimensions": dims,
        "evidence": evidence,
        "keywords": kws,
        "hotspots": hotspots,
        "signals": signals,
    }


def valid_token(w: str, lex: Lexicon) -> bool:
    if not w or len(w) < 2:
        return False
    if w in lex.stopwords or w.lower() in lex.stopwords:
        return False
    if NON_WORD_RE.match(w):
        return False
    if LATIN_RE.match(w):
        return w.lower() in lex.whitelist
    if len(w) > 8:
        return False
    if w.isdigit():
        return False
    return True


def main():
    ap = argparse.ArgumentParser(description="把 dataset.jsonl 分析成 analysis.json")
    ap.add_argument("--in", dest="inp", required=True, help="dataset.jsonl 路径")
    ap.add_argument("--out", required=True, help="输出 analysis.json 路径")
    ap.add_argument("--top-k", type=int, default=DEFAULT_CFG["top_k"])
    args = ap.parse_args()

    lex = Lexicon()
    cfg = dict(DEFAULT_CFG)
    cfg["top_k"] = args.top_k

    rows = load_dataset(Path(args.inp))
    print(f"载入 {len(rows)} 个视频")

    # 第一遍：统计文档频次（用于 IDF 与全局关键词）
    df: Counter = Counter()
    for rec in rows:
        units, _ = video_units(rec, lex)
        seen = set()
        for u in units:
            for w in jieba.lcut(u["text"]):
                if valid_token(w, lex):
                    seen.add(w)
        df.update(seen)

    videos = []
    for i, rec in enumerate(rows, 1):
        print(f"  分析 ({i}/{len(rows)}) {rec.get('bvid')}", flush=True)
        videos.append(analyze_video(rec, lex, df, len(rows), cfg))

    # 全局关键词：跨视频聚合
    g: dict[str, dict] = {}
    for v in videos:
        for k in v["keywords"]:
            e = g.setdefault(
                k["word"],
                {"word": k["word"], "count": 0, "videos": 0, "dim_votes": Counter(), "pol": 0.0, "evidence": []},
            )
            e["count"] += k["count"]
            e["videos"] += 1
            e["dim_votes"][k["dim"]] += k["score"]
            e["pol"] += k["polarity"] * k["score"]
            e["evidence"] += k["evidence"]
    gk = []
    for w, e in g.items():
        if e["videos"] < 2 and len(videos) > 3:
            continue
        dim = e["dim_votes"].most_common(1)[0][0]
        gk.append(
            {
                "word": w,
                "count": e["count"],
                "videos": e["videos"],
                "dim": dim,
                "polarity": 1 if e["pol"] > 0 else (-1 if e["pol"] < 0 else 0),
                "evidence": e["evidence"][:3],
            }
        )
    gk.sort(key=lambda x: -(x["count"] * len(str(x["videos"])) + x["count"]))

    out = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "config": cfg,
        "n_videos": len(videos),
        "videos": videos,
        "global_keywords": gk[:60],
        "dimension_labels": {d: lex.raw["dimensions"][d]["label"] for d in lex.dims},
    }
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    tot_units = sum(v["text_stat"]["effective"] for v in videos)
    print(f"完成：有效文本单元 {tot_units} 条 → {args.out}")


if __name__ == "__main__":
    main()
