#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""B 站登录助手 —— 让采集脚本拿到「已登录」状态，从而获取完整评论。

未登录时 B 站评论接口每个视频只返回 3 条且无法翻页，登录后恢复为
每页 20 条、可正常翻页，评论证据量提升两个数量级。

用法：
    python login.py                  # 终端二维码扫码登录（推荐，无需浏览器窗口）
    python login.py --browser        # 改用浏览器窗口抓取（GUI 环境可用时）
    python login.py --status         # 查看当前登录状态与评论通道能力
    python login.py --sessdata XXX   # 手动粘贴 SESSDATA（从浏览器 F12 复制）
    python login.py --logout         # 删除本地保存的登录凭证

安全说明：
    * 只保存 Cookie，不保存账号密码。
    * 存放位置在仓库之外：Windows 为 %APPDATA%/video-course-miner/config.json，
      macOS/Linux 为 ~/.config/video-course-miner/config.json，权限 600。
    * Cookie 等同登录凭证，请勿分享该文件、勿提交到代码仓库。
    * 登录态下采集脚本会自动把请求间隔降到 ≥2.5 秒，避免波及账号本身。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))

from bili_client import (  # noqa: E402
    CONFIG_CANDIDATES,
    CONFIG_PATH,
    KEY_COOKIES,
    BiliClient,
    BiliError,
    load_saved_cookie,
    save_cookie,
)

CDP_PORT = 9333
PROFILE_DIR = Path(__file__).resolve().parent.parent / ".browser-profile"
QR_PATH = Path(__file__).resolve().parent.parent / "qr_login.png"
LOGIN_URL = "https://www.bilibili.com/"

QR_GEN = "https://passport.bilibili.com/x/passport-login/web/qrcode/generate"
QR_POLL = "https://passport.bilibili.com/x/passport-login/web/qrcode/poll"
QR_STATE = {
    0: "登录成功",
    86101: "等待扫码…请用 B 站 App 扫一扫",
    86090: "已扫码，请在手机上点「确认登录」",
    86038: "二维码已过期",
}


def qr_login(timeout: int = 180) -> str:
    """扫码登录：生成二维码图片 → 轮询状态 → 成功后取回 Cookie。

    不依赖浏览器窗口，纯 HTTP 接口，最稳定。
    """
    try:
        import qrcode
    except ImportError:
        raise SystemExit("缺少依赖：pip install \"qrcode[pil]\"")

    s = requests.Session()
    s.headers.update({
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Referer": "https://www.bilibili.com/",
    })
    g = s.get(QR_GEN, timeout=15).json()
    if g.get("code") != 0:
        raise SystemExit(f"获取二维码失败：{g.get('message')}")
    key = g["data"]["qrcode_key"]

    img = qrcode.make(g["data"]["url"])
    img = img.resize((360, 360)) if hasattr(img, "resize") else img
    QR_PATH.parent.mkdir(parents=True, exist_ok=True)
    img.save(QR_PATH)

    print(f"QR_PATH::{QR_PATH}", flush=True)
    print("请用 B 站手机 App 扫描上方二维码（我的 → 右上角扫一扫）", flush=True)

    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        try:
            p = s.get(QR_POLL, params={"qrcode_key": key}, timeout=15).json()
        except Exception:
            time.sleep(2)
            continue
        d = p.get("data") or {}
        code = d.get("code")
        if code == 0:
            jar = s.cookies.get_dict()
            order = [k for k in KEY_COOKIES if k in jar]
            rest = [k for k in jar if k not in order]
            ck = "; ".join(f"{k}={jar[k]}" for k in order + rest)
            if "SESSDATA" not in ck:
                raise SystemExit("登录返回成功但未拿到 SESSDATA，请重试或改用手动模式")
            print("  扫码确认成功", flush=True)
            return ck
        msg = QR_STATE.get(code, f"状态码 {code}")
        if msg != last:
            print(f"  {msg}", flush=True)
            last = msg
        if code == 86038:
            raise SystemExit("二维码已过期，请重新运行 python login.py --qrcode")
        time.sleep(2)
    raise SystemExit("等待超时。重新运行：python login.py --qrcode")


BROWSERS = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
]


def find_browser() -> str | None:
    for p in BROWSERS:
        if Path(p).exists():
            return p
    return None


# ---------------------------------------------------------------- CDP 抓取
def _cdp_cookies(port: int) -> list[dict]:
    """通过 Chrome DevTools Protocol 读取浏览器上下文里的全部 Cookie。

    优先用「浏览器级」会话：一次能拿到所有标签页、所有 context 的 Cookie，
    且包含 HttpOnly 的 SESSDATA（document.cookie 读不到它）。
    Page 级作为回退。
    """
    try:
        from websocket import create_connection
    except ImportError:
        raise SystemExit("缺少依赖：pip install websocket-client")

    endpoints: list[str] = []
    try:
        ver = requests.get(f"http://127.0.0.1:{port}/json/version", timeout=3).json()
        if ver.get("webSocketDebuggerUrl"):
            endpoints.append(ver["webSocketDebuggerUrl"])
    except Exception:
        pass
    try:
        targets = requests.get(f"http://127.0.0.1:{port}/json/list", timeout=3).json()
        for t in targets:
            if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                endpoints.append(t["webSocketDebuggerUrl"])
    except Exception:
        pass

    for url in endpoints:
        try:
            ws = create_connection(url, timeout=5, suppress_origin=True)
        except Exception:
            continue
        try:
            for i, method in enumerate(("Storage.getCookies", "Network.getAllCookies"), 1):
                try:
                    ws.send(json.dumps({"id": i, "method": method}))
                except Exception:
                    break
                deadline = time.time() + 5
                while time.time() < deadline:
                    try:
                        msg = json.loads(ws.recv())
                    except Exception:
                        break
                    if msg.get("id") != i:
                        continue
                    cookies = (msg.get("result") or {}).get("cookies") or []
                    if cookies:
                        return cookies
                    break
        finally:
            try:
                ws.close()
            except Exception:
                pass
    return []


def _to_header(cookies: list[dict]) -> str:
    """把 CDP 返回的 Cookie 列表转成请求头字符串（优先保留关键键，B 站域限定）。"""
    picked: dict[str, str] = {}
    for c in cookies:
        dom = c.get("domain", "")
        if "bilibili.com" not in dom and "biliapi" not in dom:
            continue
        name = c.get("name")
        if name:
            picked[name] = c.get("value", "")
    order = [k for k in KEY_COOKIES if k in picked]
    rest = [k for k in picked if k not in order]
    return "; ".join(f"{k}={picked[k]}" for k in order + rest)


def launch_and_grab(wait: int = 300) -> str:
    """启动独立浏览器实例，等用户登录，然后把 Cookie 抓回来。"""
    exe = find_browser()
    if not exe:
        raise SystemExit(
            "未找到 Chrome / Edge。请改用：python login.py --sessdata <SESSDATA>"
        )

    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    print(f"启动浏览器：{Path(exe).name}")
    print(f"  profile: {PROFILE_DIR}")
    print("  → 请在弹出的窗口里登录 B 站（扫码 / 账号密码均可），登录成功后本程序会自动继续。\n")

    proc = subprocess.Popen(
        [
            exe,
            f"--remote-debugging-port={CDP_PORT}",
            f"--user-data-dir={PROFILE_DIR}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=Translate",
            LOGIN_URL,
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    # 等 CDP 端口就绪
    for _ in range(40):
        try:
            requests.get(f"http://127.0.0.1:{CDP_PORT}/json/version", timeout=1)
            break
        except Exception:
            time.sleep(0.5)
    else:
        proc.terminate()
        raise SystemExit("浏览器调试端口未能启动，请重试或改用手动模式。")

    ck = ""
    t0 = time.time()
    try:
        while time.time() - t0 < wait:
            try:
                cookies = _cdp_cookies(CDP_PORT)
            except Exception:
                cookies = []
            cand = _to_header(cookies)
            if "SESSDATA=" in cand:
                # 有 SESSDATA 不代表有效（可能是过期残留），必须实测
                r = verify(cand)
                if r["ok"]:
                    ck = cand
                    break
            left = int(wait - (time.time() - t0))
            print(f"  等待登录… 剩余 {left:3d}s", end="\r", flush=True)
            time.sleep(2)
    finally:
        try:
            proc.terminate()
        except Exception:
            pass

    print()
    if not ck:
        raise SystemExit("超时未检测到有效登录。可重试，或改用 --sessdata 手动方式。")
    return ck


# ---------------------------------------------------------------- 校验与探测
def verify(cookie: str) -> dict:
    c = BiliClient(min_interval=0.5, retries=2, cookie=cookie)
    return c.verify_login()


def probe_comments(cookie: str) -> dict:
    """实测评论通道：每页条数 / 能否翻页。这是登录前后最本质的差别。"""
    c = BiliClient(min_interval=1.5, retries=2, cookie=cookie)
    info = {}
    try:
        v = c.video_info("BV1GJ411x7h7")
        aid, title = v["aid"], v["title"]
    except BiliError as e:
        return {"error": str(e)}
    pages = []
    for pn in (1, 2):
        try:
            d = c._get_json(
                "https://api.bilibili.com/x/v2/reply",
                {"type": 1, "oid": aid, "pn": pn, "ps": 20, "sort": 2},
                use_cache=False,
            )
        except BiliError as e:
            pages.append({"pn": pn, "error": str(e)})
            continue
        data = d.get("data") or {}
        replies = data.get("replies") or []
        total = (data.get("page") or {}).get("count")
        rid = replies[0]["rpid"] if replies else None
        r2 = replies[1]["rpid"] if len(replies) > 1 else None
        pages.append({
            "pn": pn,
            "n": len(replies),
            "total": total,
            "first_rpid": rid,
            "distinct_from_next": rid != r2,
        })
    info["video"] = title[:40]
    info["pages"] = pages
    total = (pages[0].get("total") if pages else None) or 0
    n1 = pages[0].get("n", 0) if pages else 0
    info["mode"] = "登录态完整评论" if n1 >= 10 else "游客态（仅 3 条）"
    info["coverage"] = n1 * 2 if len(pages) > 1 else n1
    info["total_comments"] = total
    # 翻页有效性：第 2 页首条与第 1 页首条不同，说明真的翻过去了
    if len(pages) > 1 and pages[1].get("n") and pages[0].get("n"):
        info["pagination_works"] = pages[1].get("first_rpid") != pages[0].get("first_rpid")
    return info


def print_status() -> None:
    ck = load_saved_cookie() or os.environ.get("BILI_COOKIE", "")
    src = "本地配置文件" if load_saved_cookie() else ("环境变量" if ck else "无")
    print("=" * 58)
    print(f"凭证来源：{src}")
    if ck:
        r = verify(ck)
        if r["ok"]:
            print(f"登录状态：已登录　用户：{r['uname']}（UID {r['mid']}，Lv{r['level']}）")
        else:
            print(f"登录状态：无效 — {r['msg']}")
            print("  → 运行 python login.py 重新登录")
            return
    else:
        print("登录状态：游客（评论每视频仅 3 条且无法翻页）")
        print("  → 运行 python login.py 登录后可获取完整评论")
        return

    print("正在实测评论通道…")
    p = probe_comments(ck)
    if p.get("error"):
        print(f"  探测失败：{p['error']}")
    else:
        print(f"  模式：{p['mode']}")
        for pg in p["pages"]:
            if pg.get("error"):
                print(f"    第 {pg['pn']} 页：失败 {pg['error']}")
            else:
                print(f"    第 {pg['pn']} 页：{pg['n']} 条（该视频评论总数 {pg['total']}）")
        if "pagination_works" in p:
            print(f"  翻页：{'可用' if p['pagination_works'] else '无效（两页内容相同）'}")
    print("=" * 58)


def main() -> None:
    ap = argparse.ArgumentParser(description="B 站登录助手：给采集脚本接入登录态")
    ap.add_argument("--qrcode", action="store_true",
                    help="扫码登录（默认方式，不依赖浏览器窗口）")
    ap.add_argument("--browser", action="store_true",
                    help="改用浏览器窗口抓取 Cookie（需要桌面图形环境）")
    ap.add_argument("--status", action="store_true", help="查看当前登录状态")
    ap.add_argument("--sessdata", help="手动指定 SESSDATA（也可传完整 Cookie 串）")
    ap.add_argument("--logout", action="store_true", help="删除本地保存的凭证")
    ap.add_argument("--wait", type=int, default=300, help="等待登录的超时秒数")
    args = ap.parse_args()

    if args.status:
        print_status()
        return

    if args.logout:
        removed = []
        for p in CONFIG_CANDIDATES:
            try:
                if p.exists():
                    p.unlink()
                    removed.append(str(p))
            except Exception:
                pass
        if removed:
            for r in removed:
                print(f"已删除 {r}")
        else:
            print("本地没有保存的凭证。")
        print("提示：若担心凭证泄露，请到 B 站「账号安全」里退出全部设备，令旧 Cookie 失效。")
        return

    if args.sessdata:
        ck = args.sessdata.strip()
        if "=" not in ck:
            ck = f"SESSDATA={ck}"
        elif "SESSDATA" in ck and ";" not in ck:
            pass
        r = verify(ck)
        if not r["ok"]:
            raise SystemExit(f"该凭证无效：{r['msg']}")
        print(f"校验通过：{r['uname']}（UID {r['mid']}）")
    elif args.browser:
        ck = launch_and_grab(args.wait)
        r = verify(ck)
        print(f"登录成功：{r['uname']}（UID {r['mid']}，Lv{r['level']}）")
    else:
        ck = qr_login(args.wait)
        r = verify(ck)
        if not r["ok"]:
            raise SystemExit(f"扫码返回的凭证校验失败：{r['msg']}")
        print(f"登录成功：{r['uname']}（UID {r['mid']}，Lv{r['level']}）")

    p = save_cookie(ck)
    print(f"已保存到：{p}　（文件权限已设为仅本人可读）")

    print("\n实测评论通道…")
    info = probe_comments(ck)
    if info.get("error"):
        print(f"  探测失败：{info['error']}")
    else:
        print(f"  模式：{info['mode']}")
        for pg in info["pages"]:
            if not pg.get("error"):
                print(f"    第 {pg['pn']} 页：{pg['n']} 条（总数 {pg['total']}）")
        if "pagination_works" in info:
            print(f"  翻页：{'可用' if info['pagination_works'] else '无效'}")

    print("\n下一步：直接重跑采集即可自动使用登录态")
    print('  python collect.py --keywords "数字电路 速成" --out ./data/run1')


if __name__ == "__main__":
    main()
