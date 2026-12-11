# -*- coding: utf-8 -*-
"""
贴吧日报 · 自动版（第 2 课）

跟 tieba.py 的区别：这个会自己跑完一整条链，不需要人盯着。

   抓 → 生成日报 → 存文件 → 发到 QQ

配置在下面 CONFIG 区，改吧名就改 BARS。

跑法：
    python daily.py            正常跑（抓 + 发）
    python daily.py --dry      只生成不发（调试用）

为什么不用 DSH：
    DSH 会话要花模型额度，而且得有人开着。这个纯 Python 脚本
    直接调 NapCat 的 HTTP 接口发消息，机器开着就能跑。
"""

import hashlib
import json
import os
import sys
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

# ---------------------------------------------------------------- 配置

BARS = ["大肥鱼", "deepseek"]          # 想抓几个吧就写几个
TOP_N = 6                              # 每个吧显示前几条
OUT_DIR = r"D:\学习\爬虫练习\01-贴吧\output"

# NapCat（QQ 机器人）地址与凭据
NAPCAT_BASE = "http://127.0.0.1:3000"
NAPCAT_CONFIG = r"C:\Users\35003\.dsh-qq-access\config.json"
OWNER_QQ = os.getenv("OWNER_QQ", "")          # 发给谁，用环境变量传，别硬编码

# 贴吧接口
SECRET = "tiebaclient!!!"
BASE = "https://c.tieba.baidu.com"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TIMEOUT = 15

LOG_PATH = os.path.join(OUT_DIR, "run.log")


def log(msg):
    """同时打到控制台和日志文件（计划任务跑的时候没有控制台）。"""
    print(msg, file=sys.stderr)
    try:
        os.makedirs(OUT_DIR, exist_ok=True)
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


# ---------------------------------------------------------------- 抓取

def sign_params(params):
    merged = {"client_type": "2", "client_version": "12.34.0.1", **params}
    raw = "".join(f"{k}={merged[k]}" for k in sorted(merged))
    merged["sign"] = hashlib.md5((raw + SECRET).encode("utf-8")).hexdigest().upper()
    return urlencode(merged)


def fetch_json(path, params):
    url = f"{BASE}{path}?{sign_params(params)}"
    req = Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urlopen(req, timeout=TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def get_threads(bar):
    data = fetch_json(
        "/c/f/frs/page",
        {"kw": bar, "pn": "1", "rn": "30", "st_type": "tb_frslist", "word": bar},
    )
    if data.get("error_code"):
        raise RuntimeError(f"{bar}: error_code={data['error_code']}")

    out = []
    # thread_list 在顶层，不在 data.data 里（这是坑）
    for t in data.get("thread_list") or []:
        author = t.get("author") or {}
        out.append(
            {
                "title": (t.get("title") or "").strip(),
                "author": author.get("name_show") or author.get("name") or "匿名",
                "replies": t.get("reply_num") or 0,
                "views": t.get("view_num") or 0,
                "is_top": bool(t.get("is_top")),
                "created": t.get("create_time") or 0,
            }
        )
    return out


# ---------------------------------------------------------------- 生成

def fmt_time(ts):
    return time.strftime("%m-%d %H:%M", time.localtime(ts)) if ts else "??"


def build_report(bar, threads, top=TOP_N):
    normal = [t for t in threads if not t["is_top"]]
    normal.sort(key=lambda t: t["replies"], reverse=True)
    hot = normal[:top]

    lines = [f"【{bar}吧 · 热帖日报】{time.strftime('%m-%d')}"]
    if not hot:
        lines.append("今天没什么动静。")
        return "\n".join(lines)

    total = sum(t["replies"] for t in threads)
    lines.append(f"共 {len(threads)} 帖 / {total} 条回复")
    for i, t in enumerate(hot, 1):
        mark = "🔥" if t["replies"] >= 50 else ("＋" if t["replies"] >= 10 else "·")
        lines.append(f"{i}.{mark} {t['title']}")
        lines.append(f"   {t['replies']}回复 / {t['views']}浏览 · {t['author']}")
    return "\n".join(lines)


def build_all():
    parts = []
    for bar in BARS:
        try:
            threads = get_threads(bar)
            parts.append(build_report(bar, threads))
            log(f"  [ok] {bar}吧 {len(threads)} 帖")
        except Exception as e:
            parts.append(f"【{bar}吧】抓取失败：{e}")
            log(f"  [fail] {bar}: {e}")
        time.sleep(1.5)  # 礼貌间隔
    return "\n\n".join(parts)


# ---------------------------------------------------------------- 发送

def napcat_token():
    with open(NAPCAT_CONFIG, encoding="utf-8-sig") as f:
        cfg = json.load(f)
    return (cfg.get("onebot") or {}).get("token") or ""


def send_qq(text):
    """通过 NapCat 发私聊消息，返回 (是否成功, 说明)。"""
    token = napcat_token()
    if not token:
        return False, "没从 config.json 读到 onebot.token"

    body = json.dumps(
        {"user_id": int(OWNER_QQ), "message": [{"type": "text", "data": {"text": text}}]},
        ensure_ascii=False,
    ).encode("utf-8")

    req = Request(
        f"{NAPCAT_BASE}/send_private_msg",
        data=body,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        if data.get("status") == "ok" or data.get("retcode") == 0:
            return True, "已发送"
        return False, f"接口返回：{json.dumps(data, ensure_ascii=False)[:200]}"
    except Exception as e:
        return False, f"请求失败：{e}"


# ---------------------------------------------------------------- 入口

def main():
    dry = "--dry" in sys.argv
    os.makedirs(OUT_DIR, exist_ok=True)

    log("开始抓取")
    report = build_all()

    # 存档：每次一份，方便回看
    stamp = time.strftime("%Y%m%d-%H%M%S")   # 带秒，避免同一分钟覆盖
    path = os.path.join(OUT_DIR, f"日报-{stamp}.txt")
    with open(path, "w", encoding="utf-8") as f:
        f.write(report)
    log(f"  已存档 {path}")

    print("\n" + report)

    if dry:
        log("  [--dry] 跳过发送")
        return 0

    ok, msg = send_qq(report)
    log(f"  {'[发成功]' if ok else '[发失败]'} {msg}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
