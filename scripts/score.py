# -*- coding: utf-8 -*-
"""评分层：三维原始指标 → 同批次标准化 → 硬性扣分 → 贝叶斯收缩 → 置信度 → 场景排序。

为什么要做「同批次标准化」：
  弹幕/评论里「听不懂」「太快」这类短句天生比「讲得清楚」高频，
  若直接用绝对净情感映射成分数，任何课程都会被压低（实测 4 门课清楚度只有 15~22 分，
  但这并不代表它们都很差，只代表「抱怨比夸奖更容易被说出口」）。
  因此对外展示的 0~100 分采用**相对分**：50 分 = 本批次中位水平，
  高于 50 表示在该维度优于同批其他课程。绝对量级（正/负提及率、证据条数）同时保留，
  在报告中并列展示，避免「分数好看但证据稀薄」。

可复算性：每一维分数 = f(net_d, sat_d, 同批均值/标准差)，全部参数写进 ranking.json。
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

WEIGHTS = {"clarity": 0.40, "practical": 0.30, "helpful": 0.30}
SCENARIOS = {
    "overall": {"label": "综合最佳", "w": {"clarity": 0.40, "practical": 0.30, "helpful": 0.30}},
    "beginner": {"label": "零基础首选", "w": {"clarity": 0.45, "helpful": 0.35, "practical": 0.20}},
    "cram": {"label": "考前突击", "w": {"clarity": 0.25, "practical": 0.45, "helpful": 0.30}},
    "efficient": {"label": "单位时间最划算", "w": {"clarity": 0.35, "practical": 0.35, "helpful": 0.30}},
}

EVIDENCE_MIN = 12.0      # 证据充足度门槛 = max(12, 有效单元数 × 3%)
EVIDENCE_RATIO = 0.03
SPREAD_FLOOR = 0.12      # 同批标准差下限，防止批内高度一致时被放大成极端分
PRIOR_K = 25.0           # 贝叶斯收缩强度（向 50 分收缩）
LEVELS = {3: "高", 2: "中", 1: "低"}
DIMS = ("clarity", "practical", "helpful")


def _clamp(x, lo=0.0, hi=100.0):
    return max(lo, min(hi, x))


# ---------------------------------------------------------------- 第一层：原始指标
def raw_metrics(v: dict) -> dict:
    dims, sig, ts = v["dimensions"], v["signals"], v["text_stat"]
    N = max(ts["effective"], 1)
    need = max(EVIDENCE_MIN, EVIDENCE_RATIO * N)

    raw, sat, rates = {}, {}, {}
    for d in DIMS:
        s = dims[d]
        st = min(1.0, s["n"] / need)
        # 净平衡 × 证据充足度：讨论得越少，越往 0 靠（既不虚高也不误杀）
        raw[d] = math.tanh(1.8 * s["net"]) * (0.30 + 0.70 * st)
        sat[d] = round(st, 3)
        rates[d] = {
            "pos_rate": round(s["pos"] / N * 100, 3),   # 正向加权提及率（%）
            "neg_rate": round(s["neg"] / N * 100, 3),   # 负向加权提及率（%）
            "evidence": s["n"],                          # 该维度证据句数
            "mention_rate": round(s["n"] / N * 100, 3),
        }

    # 辅助信号：小额加分，封顶后不足以改变排序主逻辑
    like_n = min(1.0, sig["like_rate"] / 0.04)
    fav_n = min(1.0, sig["fav_rate"] / 0.02)
    coin_n = min(1.0, sig["coin_like"] / 0.5)
    engagement = 0.5 * like_n + 0.25 * fav_n + 0.25 * coin_n
    bonus = {
        "clarity": 2.0 * min(1.0, sig["dm_per_min"] / 40),
        "practical": 4.0 * min(1.0, sig["dm_per_min"] / 25),
        "helpful": 3.0 * (engagement - 0.5)
        + 6.0 * math.tanh(3 * sig["result_ratio"])
        + 3.0 * min(1.0, sig["completion_ratio"] / 0.02),
    }
    return {"raw": raw, "sat": sat, "rates": rates, "bonus": bonus,
            "engagement": round(engagement, 3), "N": N}


# ---------------------------------------------------------------- 第二层：标准化与汇总
def finalize(v: dict, m: dict, mu: dict, sd: dict, prior_k: float = PRIOR_K) -> dict:
    N, ts, sig = m["N"], v["text_stat"], v["signals"]
    scores = {}
    for d in DIMS:
        z = (m["raw"][d] - mu[d]) / max(sd[d], SPREAD_FLOOR)
        z = max(-2.5, min(2.5, z))
        scores[d] = _clamp(50 + 17 * z + m["bonus"][d])

    overall = sum(WEIGHTS[d] * scores[d] for d in DIMS)

    # 硬性扣分（相对分空间，额度收窄以免覆盖主体结论）
    penalties = []
    if ts["ad_ratio"] > 0.03:
        p = 14 * min(1.0, ts["ad_ratio"] / 0.12)
        penalties.append({"item": "广告/引流占比过高", "delta": -round(p, 1),
                          "detail": f"广告类文本占比 {ts['ad_ratio'] * 100:.1f}%（阈值 3%）"})
    out = v["dimensions"].get("outdated") or {"neg": 0, "n": 0}
    out_ratio = out["n"] / N
    if out["neg"] > 1 and out_ratio > 0.005:
        p = 8 * min(1.0, out_ratio / 0.03)
        penalties.append({"item": "内容时效性质疑", "delta": -round(p, 1),
                          "detail": f"「过时/版本旧」类提及 {out['n']} 处，占有效文本 {out_ratio * 100:.2f}%"})
    gap = sig.get("duration_gap") or 0.0
    if gap >= 1.6:
        p = min(6.0, 3.0 * (gap - 1.2))
        penalties.append({"item": "标题时长与实际不符", "delta": -round(p, 1),
                          "detail": f"标题宣称 {sig['claimed_hours']:.1f}h，实际 {v['duration_h']:.1f}h（虚标 {gap:.1f}×）"})
    pen = sum(p["delta"] for p in penalties)
    net = _clamp(overall + pen)

    # 贝叶斯收缩：小样本向 50（本批中位）回归
    smooth = (N * net + prior_k * 50.0) / (N + prior_k)

    # 置信度：与分数解耦，低置信度不进首选
    level = 3 if N >= 250 else (2 if N >= 80 else 1)
    if ts["spam_ratio"] > 0.35:
        level -= 1
    if ts["ad_ratio"] > 0.10:
        level -= 1
    if sig["freshness_years"] > 4:
        level -= 1
    level = max(1, min(3, level))

    warnings = []
    if N < 80:
        warnings.append(f"有效文本仅 {N} 条，结论稳定性有限")
    if sig["freshness_years"] > 3:
        warnings.append(f"发布已 {sig['freshness_years']:.1f} 年，考纲/教材可能已变")
    if ts["ad_ratio"] > 0.03:
        warnings.append("评论区存在课程引流，正向评价需打折")
    if ts["spam_ratio"] > 0.35:
        warnings.append(f"刷屏/无效文本占 {ts['spam_ratio'] * 100:.0f}%，样本质量偏低")
    if level == 1:
        warnings.append("置信度低：不进入首选推荐，仅作参考")

    keep = ("bvid", "query", "title", "up", "url", "duration", "duration_h",
            "pubdate_str", "stat", "text_stat", "keywords", "evidence", "tname", "hotspots")
    return {
        **{k: v.get(k) for k in keep},
        "scores": {d: round(scores[d], 1) for d in DIMS},
        "raw_index": {d: round(m["raw"][d], 4) for d in DIMS},
        "saturation": m["sat"],
        "rates": m["rates"],
        "bonus": {d: round(m["bonus"][d], 2) for d in DIMS},
        "penalties": penalties,
        "net_score": round(net, 1),
        "score": round(smooth, 1),
        "confidence": {"level": level, "label": LEVELS[level], "effective": N,
                       "spam_ratio": ts["spam_ratio"]},
        "warnings": warnings,
        "signals": sig,
    }


def build_reasons(r: dict, labels: dict) -> dict:
    """分数 → 人话 + 强制证据引用（可回溯到原文）。"""
    out = {}
    for d in DIMS:
        s = r["scores"][d]
        rt = r["rates"][d]
        pos = (r["evidence"].get(d) or {}).get("positive") or []
        neg = (r["evidence"].get(d) or {}).get("negative") or []
        parts = [f"{s:.0f} 分（本批{'高于' if s >= 50 else '低于'}中位 {abs(s - 50):.0f}）"]
        if pos:
            parts.append(f"代表好评「{pos[0]['text']}」")
        if neg and s < 52:
            parts.append(f"代表差评「{neg[0]['text']}」")
        parts.append(f"正向提及 {rt['pos_rate']:.2f}% / 负向 {rt['neg_rate']:.2f}%")
        out[d] = {"label": labels.get(d, d), "score": s, "text": "；".join(parts)}
    return out


def main():
    ap = argparse.ArgumentParser(description="analysis.json → ranking.json")
    ap.add_argument("--in", dest="inp", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--prior-k", type=float, default=PRIOR_K)
    args = ap.parse_args()

    data = json.loads(Path(args.inp).read_text(encoding="utf-8"))
    videos = data["videos"]
    if not videos:
        raise SystemExit("analysis.json 中没有视频")
    labels = data.get("dimension_labels") or {}

    metrics = [raw_metrics(v) for v in videos]
    mu, sd, single = {}, {}, len(videos) < 2
    for d in DIMS:
        vals = [m["raw"][d] for m in metrics]
        mu[d] = sum(vals) / len(vals)
        var = sum((x - mu[d]) ** 2 for x in vals) / max(len(vals) - 1, 1)
        sd[d] = 0.33 if single else math.sqrt(var)

    scored = [finalize(v, m, mu, sd, args.prior_k) for v, m in zip(videos, metrics)]
    for r in scored:
        r["reasons"] = build_reasons(r, labels)

    boards = {}
    for key, cfg in SCENARIOS.items():
        if key == "efficient":
            arr = sorted(scored, key=lambda r: -(r["score"] / max(r["duration_h"], 0.3)))
        else:
            def sc(r, w=cfg["w"]):
                base = sum(w[d] * r["scores"][d] for d in w)
                if key == "beginner" and r["scores"]["clarity"] < 52:
                    base -= 6          # 零基础场景：讲不清直接降权
                if key == "cram" and r["duration_h"] <= 4:
                    base += 5          # 考前突击：4 小时内加分
                return base
            arr = sorted(scored, key=lambda r: -sc(r))
        top = [r for r in arr if r["confidence"]["level"] >= 2][:3] or arr[:3]
        rest = [r for r in arr if r not in top][:2]
        boards[key] = {"label": cfg["label"], "weights": cfg["w"],
                       "top": [r["bvid"] for r in top], "backup": [r["bvid"] for r in rest]}

    # 避雷区：只有「负向提及明显占优」才列，避免相对分误伤正常课程
    avoid = []
    for r in sorted(scored, key=lambda r: r["score"])[:3]:
        if r["score"] >= 48:
            continue
        neg_rate = max(r["rates"][d]["neg_rate"] for d in DIMS)
        pos_rate = max(r["rates"][d]["pos_rate"] for d in DIMS)
        if neg_rate < 0.8 or neg_rate <= pos_rate:
            continue
        worst = max(DIMS, key=lambda d: r["rates"][d]["neg_rate"])
        neg = (r["evidence"].get(worst) or {}).get("negative") or []
        avoid.append({"bvid": r["bvid"], "title": r["title"], "up": r["up"],
                      "score": r["score"], "worst": worst,
                      "worst_score": r["scores"][worst],
                      "neg_rate": r["rates"][worst]["neg_rate"],
                      "reason": neg[0]["text"] if neg else "负向提及集中且缺少正向证据",
                      "warnings": r["warnings"]})

    out = {
        "generated_at": data.get("generated_at"),
        "config": {
            "weights": WEIGHTS, "prior_k": args.prior_k,
            "score_space": "同批次相对分：50 = 本批中位水平",
            "normalizer": {d: {"mu": round(mu[d], 4), "sd": round(sd[d], 4)} for d in DIMS},
            "evidence_rule": f"充足度 = min(1, 证据句数 / max({EVIDENCE_MIN:.0f}, "
                             f"{EVIDENCE_RATIO:.0%} × 有效单元数))",
            "single_video": single,
        },
        "count": len(scored),
        "boards": boards,
        "videos": sorted(scored, key=lambda r: -r["score"]),
        "avoid": avoid,
        "global_keywords": data.get("global_keywords", []),
        "dimension_labels": labels,
    }
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"完成：{len(scored)} 个课程完成评分（相对分，50 = 本批中位）→ {args.out}")
    for r in out["videos"][:6]:
        print(f"  {r['score']:5.1f} [{r['confidence']['label']}] {r['title'][:34]}  "
              f"清楚{r['scores']['clarity']:.0f}/实用{r['scores']['practical']:.0f}/"
              f"帮助{r['scores']['helpful']:.0f}")


if __name__ == "__main__":
    main()
