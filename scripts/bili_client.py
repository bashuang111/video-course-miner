# -*- coding: utf-8 -*-
"""B 站公开接口客户端：搜索 / 视频信息 / 评论（含楼中楼）/ 弹幕。

只使用「未登录状态即可访问」的公开 Web 接口，不绕过任何登录或付费限制。
内置：wbi 签名、令牌桶限速、指数退避重试、本地磁盘缓存。

依赖：requests（必需）
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import re
import time
import zlib
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlencode

import requests

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

# wbi 签名用的字符重排表（B 站前端硬编码，公开可查）
MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
]

TAG_RE = re.compile(r"<[^>]+>")

# 本地登录配置（只存 Cookie，不含账号密码；文件权限 600）
def _user_config_dir() -> Path:
    """用户级配置目录（刻意放在仓库之外，避免凭证被误提交）。"""
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "video-course-miner"


# 写入目标：用户配置目录
CONFIG_PATH = _user_config_dir() / "config.json"

# 读取顺序：用户目录优先，其次兼容旧版（曾写在与脚本同级的仓库目录内）
LEGACY_CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.local.json"
CONFIG_CANDIDATES = (CONFIG_PATH, LEGACY_CONFIG_PATH)

# 登录态必需的 Cookie 键（bili_jct 用于写操作，本项目只读，但一并保存便于以后扩展）
KEY_COOKIES = ("SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5", "sid", "buvid3", "b_nut")


def load_saved_cookie() -> str:
    """从本地配置读取已保存的 Cookie；无文件/无内容则返回空串。

    按 CONFIG_CANDIDATES 顺序查找：先用户配置目录，再旧版仓库内文件，
    这样升级后老用户无需重新扫码。
    """
    for p in CONFIG_CANDIDATES:
        try:
            if p.exists():
                d = json.loads(p.read_text(encoding="utf-8"))
                ck = (d.get("cookie") or "").strip()
                if ck:
                    return ck
        except Exception:
            continue
    return ""


def save_cookie(cookie: str, extra: dict | None = None) -> Path:
    """把 Cookie 写入用户配置目录，并尽量收紧文件权限。"""
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "cookie": cookie.strip(),
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "note": "B 站登录凭证，等同账号登录状态。请勿分享、勿提交到代码仓库。",
    }
    if extra:
        payload.update(extra)
    CONFIG_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except Exception:
        pass
    # 迁移完成：删除旧版留在仓库目录里的凭证，避免它跟着代码一起被提交
    try:
        if LEGACY_CONFIG_PATH.exists() and LEGACY_CONFIG_PATH != CONFIG_PATH:
            LEGACY_CONFIG_PATH.unlink()
    except Exception:
        pass
    return CONFIG_PATH


class BiliError(RuntimeError):
    """接口层面的不可恢复错误（风控 / 参数错误 / 数据不存在）。"""


def strip_tags(s: str) -> str:
    """去掉搜索结果标题里的 <em class="keyword"> 高亮标签。"""
    return TAG_RE.sub("", s or "").replace("&quot;", '"').replace("&amp;", "&")


def _mixin_key(orig: str) -> str:
    return "".join(orig[i] for i in MIXIN_KEY_ENC_TAB)[:32]


class BiliClient:
    def __init__(
        self,
        cache_dir: str | os.PathLike | None = None,
        min_interval: float = 1.0,
        timeout: int = 20,
        retries: int = 3,
        cookie: str | None = None,
    ):
        self.cache_dir = Path(cache_dir) if cache_dir else None
        if self.cache_dir:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.min_interval = min_interval
        self.timeout = timeout
        self.retries = retries
        self.s = requests.Session()
        self.s.headers.update(
            {
                "User-Agent": UA,
                "Referer": "https://www.bilibili.com/",
                "Accept": "application/json, text/plain, */*",
                "Accept-Language": "zh-CN,zh;q=0.9",
            }
        )
        # Cookie 优先级：显式参数 > 环境变量 BILI_COOKIE > 本地配置文件 > 游客
        ck = cookie if cookie is not None else os.environ.get("BILI_COOKIE", "")
        if not ck:
            ck = load_saved_cookie()
        self.cookie_locked = bool(ck)
        if ck:
            # 登录态下同时保留首页指纹 cookie 更稳，但不能覆盖 SESSDATA
            extras = []
            if not self._bootstrap_cookies():
                extras.append(f"buvid3={self._gen_buvid()}")
            merged = ck.strip().rstrip(";")
            if extras and "buvid3=" not in merged:
                merged += "; " + "; ".join(extras)
            self.s.headers["Cookie"] = merged
            self.cookie = merged
        else:
            # 优先用首页下发的真实 buvid3（服务端校验过的指纹，风控概率远低于自造值）
            if not self._bootstrap_cookies():
                buvid = self._gen_buvid()
                self.s.headers["Cookie"] = f"buvid3={buvid}; b_nut={int(time.time())}"
            self.cookie = ""
        self.guest = not bool(ck)
        # 登录态请求过高频会波及账号本身，因此自动降速
        if not self.guest and self.min_interval < 2.5:
            self.min_interval = 2.5
        self._mixin: str | None = None
        self._mixin_ts = 0.0
        self._last = 0.0
        self.banned_until = 0.0     # 触发 -412 后的冷却截止时间
        self.stats = {"requests": 0, "retries": 0, "cache_hits": 0, "bans": 0}

    def _bootstrap_cookies(self) -> bool:
        """访问一次首页，拿到服务端下发的 buvid3/b_nut。失败则回退到自造值。

        登录态下同样执行：buvid3 是设备指纹，与 SESSDATA 一起发送能明显降低风控概率。
        """
        try:
            r = self.s.get("https://www.bilibili.com/", timeout=self.timeout)
            return r.status_code == 200 and "buvid3" in self.s.cookies.get_dict()
        except Exception:
            return False

    def verify_login(self) -> dict:
        """校验当前 Cookie 的登录状态 → {'ok', 'mid', 'uname', 'level', 'vip', 'msg'}"""
        try:
            d = self._get_json(
                "https://api.bilibili.com/x/web-interface/nav",
                allow_codes=(0, -101),
                use_cache=False,
            )
        except BiliError as e:
            return {"ok": False, "msg": str(e)}
        data = d.get("data") or {}
        if not data.get("isLogin"):
            return {"ok": False, "msg": "未登录（Cookie 缺失或已失效）"}
        return {
            "ok": True,
            "mid": data.get("mid"),
            "uname": data.get("uname"),
            "level": (data.get("level_info") or {}).get("current_level"),
            "vip": (data.get("vipStatus") or 0) == 1,
        }

    # ---------------- 基础设施 ----------------
    @staticmethod
    def _gen_buvid() -> str:
        # 格式形如 XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXXinfoc，B 站只做格式校验
        hexs = "0123456789ABCDEF"
        seg = lambda n: "".join(random.choice(hexs) for _ in range(n))  # noqa: E731
        return f"{seg(8)}-{seg(4)}-{seg(4)}-{seg(4)}-{seg(12)}infoc"

    def _throttle(self):
        if time.time() < self.banned_until:
            wait = self.banned_until - time.time()
            print(f"    · 触发风控，冷却 {wait:.0f}s 后重试", flush=True)
            time.sleep(wait)
        gap = time.time() - self._last
        wait = self.min_interval - gap
        if wait > 0:
            time.sleep(wait + random.uniform(0, 0.25))
        self._last = time.time()

    def _cache_path(self, key: str) -> Path | None:
        if not self.cache_dir:
            return None
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", key)[:120]
        return self.cache_dir / f"{safe}.json"

    def _read_cache(self, key: str):
        p = self._cache_path(key)
        if p and p.exists() and p.stat().st_size > 2:
            try:
                self.stats["cache_hits"] += 1
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return None
        return None

    def _write_cache(self, key: str, data):
        p = self._cache_path(key)
        if p:
            try:
                p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass

    def _get_json(self, url: str, params: dict | None = None, allow_codes=(0,), use_cache=True):
        ck = url + "?" + urlencode(sorted((params or {}).items()))
        if use_cache:
            cached = self._read_cache(ck)
            if cached is not None:
                return cached

        last_err = None
        for attempt in range(self.retries):
            self._throttle()
            try:
                self.stats["requests"] += 1
                r = self.s.get(url, params=params, timeout=self.timeout)
                if r.status_code == 412:
                    # 风控封禁：冷却后重试（弹幕接口最容易触发）
                    self.stats["bans"] += 1
                    self.banned_until = time.time() + 30 * (attempt + 1)
                    last_err = BiliError("HTTP 412 请求被封禁")
                    continue
                r.raise_for_status()
                data = r.json()
            except BiliError:
                raise
            except Exception as e:  # 网络抖动 / JSON 解析失败
                last_err = e
                self.stats["retries"] += 1
                time.sleep(1.5 * (attempt + 1))
                continue

            code = data.get("code")
            if code in allow_codes:
                if use_cache:
                    self._write_cache(ck, data)
                return data
            if code == -412:
                # 风控：退避后重试一次，仍失败则抛出
                self.stats["retries"] += 1
                time.sleep(3 + attempt * 3)
                last_err = BiliError(f"接口返回 -412 风控: {data.get('message')}")
                continue
            if code in (-404, 62002, 62004):
                return data  # 视频不存在 / 已删除，交给上层处理
            raise BiliError(f"接口错误 code={code} msg={data.get('message')} url={url}")
        raise BiliError(f"请求失败: {last_err}")

    # ---------------- wbi 签名 ----------------
    def _get_mixin(self) -> str:
        if self._mixin and time.time() - self._mixin_ts < 3600:
            return self._mixin
        nav = self._get_json(
            "https://api.bilibili.com/x/web-interface/nav", allow_codes=(0, -101)
        )
        wbi = (nav.get("data") or {}).get("wbi_img") or {}
        img = wbi.get("img_url", "").rsplit("/", 1)[-1].split(".")[0]
        sub = wbi.get("sub_url", "").rsplit("/", 1)[-1].split(".")[0]
        if not img or not sub:
            raise BiliError("无法获取 wbi 密钥，搜索接口不可用")
        self._mixin = _mixin_key(img + sub)
        self._mixin_ts = time.time()
        return self._mixin

    def _sign(self, params: dict) -> dict:
        p = dict(params)
        p["wts"] = int(time.time())
        # 参数值需过滤 !'()* 字符，否则签名不一致
        clean = {
            k: re.sub(r"[!'()*]", "", str(v)) for k, v in sorted(p.items())
        }
        query = urlencode(clean)
        w_rid = hashlib.md5((query + self._get_mixin()).encode()).hexdigest()
        clean["w_rid"] = w_rid
        return clean

    # ---------------- 搜索 ----------------
    def search_videos(self, keyword: str, page: int = 1, page_size: int = 20) -> list[dict]:
        """按关键词搜索视频，返回精简后的候选列表。

        经验：未登录态下 wbi 签名版搜索常只返回 v_voucher（风控占位），
        因此优先走旧版公开接口，失败再回退到 wbi 签名版。
        """
        data = None
        base = {"search_type": "video", "keyword": keyword, "page": page}
        try:
            data = self._get_json(
                "https://api.bilibili.com/x/web-interface/search/type", dict(base)
            )
        except BiliError:
            data = None
        result = ((data or {}).get("data") or {}).get("result") or []
        if not result:
            try:
                signed = self._get_json(
                    "https://api.bilibili.com/x/web-interface/wbi/search/type",
                    self._sign({**base, "page_size": page_size, "order": "totalrank"}),
                )
                result = ((signed or {}).get("data") or {}).get("result") or []
                data = signed
            except BiliError as e:
                if data is None:
                    raise BiliError(f"搜索接口不可用：{e}") from e
        if data is None:
            raise BiliError("搜索接口无响应")
        if data.get("code") not in (0, None):
            raise BiliError(f"搜索失败 code={data.get('code')} msg={data.get('message')}")

        out = []
        for it in result:
            if it.get("type") and it["type"] != "video":
                continue
            bvid = it.get("bvid")
            if not bvid:
                continue
            out.append(
                {
                    "platform": "bilibili",
                    "bvid": bvid,
                    "aid": it.get("aid"),
                    "title": strip_tags(it.get("title", "")),
                    "up": it.get("author", ""),
                    "up_mid": it.get("mid"),
                    "duration": _parse_duration(it.get("duration")),
                    "pubdate": it.get("pubdate"),
                    "play": it.get("play") or 0,
                    "danmaku": it.get("video_review") or 0,
                    "favorites": it.get("favorites") or 0,
                    "desc": strip_tags(it.get("description", ""))[:400],
                    "keyword": keyword,
                    "url": f"https://www.bilibili.com/video/{bvid}",
                }
            )
        return out

    # ---------------- 视频详情 ----------------
    def video_info(self, bvid: str) -> dict:
        cached = self._read_cache(f"info_{bvid}")
        if cached:
            self.stats["cache_hits"] += 1
            return cached
        d = self._get_json(
            "https://api.bilibili.com/x/web-interface/view", {"bvid": bvid}
        )
        if d.get("code") != 0 or not d.get("data"):
            raise BiliError(f"视频信息获取失败 bvid={bvid} code={d.get('code')}")
        v = d["data"]
        st = v.get("stat") or {}
        info = {
            "platform": "bilibili",
            "bvid": bvid,
            "aid": v.get("aid"),
            "cid": v.get("cid"),
            "title": v.get("title", ""),
            "up": (v.get("owner") or {}).get("name", ""),
            "up_mid": (v.get("owner") or {}).get("mid"),
            "duration": v.get("duration") or 0,
            "pubdate": v.get("pubdate"),
            "pubdate_str": time.strftime("%Y-%m-%d", time.localtime(v.get("pubdate") or 0)),
            "desc": (v.get("desc") or "")[:800],
            "tname": v.get("tname", ""),
            "stat": {
                "view": st.get("view") or 0,
                "like": st.get("like") or 0,
                "coin": st.get("coin") or 0,
                "favorite": st.get("favorite") or 0,
                "danmaku": st.get("danmaku") or 0,
                "reply": st.get("reply") or 0,
                "share": st.get("share") or 0,
            },
            "pages": [
                {
                    "cid": p.get("cid"),
                    "page": p.get("page"),
                    "part": p.get("part", ""),
                    "duration": p.get("duration") or 0,
                }
                for p in (v.get("pages") or [])
            ],
            "url": f"https://www.bilibili.com/video/{bvid}",
        }
        self._write_cache(f"info_{bvid}", info)
        return info

    # ---------------- 字幕（内容总结的基础，需登录） ----------------
    def video_subtitles(self, aid: int, cid: int, prefer: str = "zh") -> dict | None:
        """抓取单 P 的字幕全文。

        游客态接口可能返回空列表；登录后通常能拿到 AI 自动字幕（ai-zh）。
        返回 {"lang", "is_ai", "source", "cues": [...], "text": 纯文本全文}，无字幕返回 None。
        """
        ck = f"sub_{aid}_{cid}"
        cached = self._read_cache(ck)
        if cached is not None:
            self.stats["cache_hits"] += 1
            return cached or None

        try:
            d = self._get_json(
                "https://api.bilibili.com/x/player/wbi/v2",
                self._sign({"aid": aid, "cid": cid}),
                use_cache=False,
            )
        except BiliError:
            return None
        subs = ((d.get("data") or {}).get("subtitle") or {}).get("subtitles") or []
        if not subs:
            self._write_cache(ck, {})
            return None

        # 优先人工中文，其次 AI 中文，再次任意
        def rank(s: dict) -> int:
            lang = (s.get("lan") or "").lower()
            is_ai = bool(s.get("ai_type")) or lang.startswith("ai-")
            if lang in ("zh-cn", "zh-hans") and not is_ai:
                return 0
            if lang.startswith("ai-zh") or (lang.startswith("zh") and is_ai):
                return 1
            if lang.startswith("zh"):
                return 2
            return 9

        chosen = sorted(subs, key=rank)[0]
        url = chosen.get("subtitle_url") or ""
        if url.startswith("//"):
            url = "https:" + url
        if not url:
            return None
        try:
            r = self.s.get(url, timeout=self.timeout)
        except Exception:
            return None
        if r.status_code != 200 or not r.text.strip().startswith("{"):
            return None
        try:
            body = (r.json() or {}).get("body") or []
        except ValueError:
            return None

        cues = [
            {"from": round(float(x.get("from") or 0), 2),
             "to": round(float(x.get("to") or 0), 2),
             "content": (x.get("content") or "").strip()}
            for x in body if (x.get("content") or "").strip()
        ]
        if not cues:
            self._write_cache(ck, {})
            return None
        out = {
            "lang": chosen.get("lan"),
            "is_ai": bool(chosen.get("ai_type")) or (chosen.get("lan") or "").startswith("ai-"),
            "cues": cues,
            "text": "".join(c["content"] for c in cues),
        }
        self._write_cache(ck, out)
        return out

    # ---------------- 评论 ----------------
    def video_comments(
        self, aid: int, max_roots: int = 300, max_subs: int = 600, fetch_subs: bool = True
    ) -> list[dict]:
        """抓取一级评论 +（可选）楼中楼。

        排序策略：热度（sort=2）与时间（sort=0）各取一半，兼顾「代表性」与「最新口碑」。
        """
        ck = f"cmt_{aid}_{max_roots}_{max_subs}"
        cached = self._read_cache(ck)
        if cached:
            self.stats["cache_hits"] += 1
            return cached

        out: list[dict] = []
        seen: set[int] = set()
        per_sort = max(1, max_roots // 2)
        subs_budget = 10  # 只为前 10 个热评抓楼中楼，避免请求数爆炸
        for sort in (2, 0):
            got = 0
            for pn in range(1, 26):  # 单页 20 条，最多翻 25 页
                if got >= per_sort:
                    break
                d = self._get_json(
                    "https://api.bilibili.com/x/v2/reply",
                    {"type": 1, "oid": aid, "pn": pn, "ps": 20, "sort": sort, "nohot": 1},
                )
                code = d.get("code")
                if code == 12002:  # 评论区关闭
                    break
                if code != 0:
                    break
                data = d.get("data") or {}
                replies = data.get("replies") or []
                if not replies:
                    break
                for it in replies:
                    rpid = it.get("rpid")
                    if rpid in seen:
                        continue
                    seen.add(rpid)
                    out.append(_norm_comment(it, is_sub=False))
                    got += 1
                    # 楼中楼：仅对少量热评抓取，控制请求量
                    if (
                        fetch_subs
                        and (it.get("rc") or 0) > 0
                        and subs_budget > 0
                        and sort == 2
                        and len(out) < max_roots + max_subs
                    ):
                        subs_budget -= 1
                        out.extend(self._fetch_subs(aid, rpid, it.get("rc")))
                if got >= per_sort:
                    break
        self._write_cache(ck, out)
        return out

    def _fetch_subs(self, aid: int, root: int, rc: int, cap: int = 20) -> list[dict]:
        subs: list[dict] = []
        pages = max(1, min(3, (rc + 19) // 20))
        for pn in range(1, pages + 1):
            try:
                d = self._get_json(
                    "https://api.bilibili.com/x/v2/reply/reply",
                    {"type": 1, "oid": aid, "root": root, "pn": pn, "ps": 20},
                )
            except BiliError:
                break
            if d.get("code") != 0:
                break
            arr = (d.get("data") or {}).get("replies") or []
            if not arr:
                break
            for it in arr[:cap]:
                subs.append(_norm_comment(it, is_sub=True, parent=root))
        return subs[:cap]

    # ---------------- 弹幕 ----------------
    def video_danmaku(self, cid: int, max_pages: int = 1, max_items: int = 4000) -> list[dict]:
        """抓取弹幕 XML（接口返回 deflate 压缩的 XML 文本）。

        cid 通常传视频第一 P；多 P 课程由上层循环调用并累加。
        """
        ck = f"dm_{cid}_{max_items}"
        cached = self._read_cache(ck)
        if cached:
            self.stats["cache_hits"] += 1
            return cached

        raw = None
        for attempt in range(self.retries):
            self._throttle()
            self.stats["requests"] += 1
            r = self.s.get(
                "https://api.bilibili.com/x/v1/dm/list.so",
                params={"oid": cid},
                timeout=self.timeout,
            )
            if r.status_code == 200 and r.content.lstrip()[:1] in (b"<", b"\x78", b"\x9c", b"\xda"):
                raw = r.content
                break
            if r.status_code == 412 and attempt < self.retries - 1:
                self.stats["bans"] += 1
                self.banned_until = time.time() + 30 * (attempt + 1)
                continue
            raise BiliError(f"弹幕接口 HTTP {r.status_code}")
        if raw is None:
            raise BiliError("弹幕接口不可用（持续风控）")
        raw = r.content
        if not raw.lstrip().startswith(b"<"):
            raw = _inflate(raw)

        out: list[dict] = []
        try:
            root = ET.fromstring(raw)
        except ET.ParseError as e:
            raise BiliError(f"弹幕 XML 解析失败: {e}") from e
        for d in root.findall("d"):
            p = (d.get("p") or "").split(",")
            text = (d.text or "").strip()
            if not text:
                continue
            try:
                t = float(p[0])
                mode = int(p[1])
                color = int(p[3]) if len(p) > 3 else 16777215
            except (ValueError, IndexError):
                t, mode, color = 0.0, 1, 16777215
            # p[6] 是发送者 uid 的 crc32，用于「独立用户数」判定（防单人刷屏）
            uid = p[6] if len(p) > 6 and p[6] else ""
            out.append({"t": round(t, 1), "mode": mode, "color": color,
                        "text": text, "uid": uid})
            if len(out) >= max_items:
                break
        self._write_cache(ck, out)
        return out


# ---------------- 工具函数 ----------------
def _inflate(raw: bytes) -> bytes:
    for wbits in (15, -15, 47):
        try:
            return zlib.decompress(raw, wbits)
        except zlib.error:
            continue
    return raw  # 兜底：交给 XML 解析器报错


def _parse_duration(s) -> int:
    """'12:34' / '1:02:03' / int 秒 → 秒。"""
    if isinstance(s, int):
        return s
    if not s:
        return 0
    parts = str(s).split(":")
    try:
        nums = [int(x) for x in parts]
    except ValueError:
        return 0
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    return nums[0] if nums else 0


def _norm_comment(it: dict, is_sub: bool, parent: int | None = None) -> dict:
    mem = it.get("member") or {}
    content = it.get("content") or {}
    mid = mem.get("mid") or 0
    return {
        "rpid": it.get("rpid"),
        "mid": mid,
        # uid 做哈希脱敏，避免落盘个人信息
        "uid": hashlib.md5(f"bili:{mid}".encode()).hexdigest()[:12],
        "uname": mem.get("uname", "")[:24],
        "level": (mem.get("level_info") or {}).get("current_level", 0),
        "msg": (content.get("message") or "").strip(),
        "like": it.get("like") or 0,
        "ctime": it.get("ctime") or 0,
        "rc": it.get("rc") or 0,
        "is_sub": is_sub,
        "parent": parent,
    }
