# -*- coding: utf-8 -*-
"""
贴吧热帖日报 —— 爬虫练习第 1 课

这个文件就是「抓 → 解析 → 输出」的最小闭环，只用标准库，不用装任何包。
跑法：
    python tieba.py 大肥鱼
    python tieba.py 原神 --top 10

为什么不用网页版 tieba.baidu.com：
    网页对普通请求一律 403「百度安全验证」，要过滑块；
    而手机客户端接口 c.tieba.baidu.com 只要按它的规则签个名就能读，返回 JSON。

签名规则（核心，爬虫里最值钱的逆向部分）：
    1. 所有参数按 key 字母序排序
    2. 拼成 key1=value1key2=value2... 的字符串（没有 & 也没有 ?）
    3. 末尾接上固定盐 'tiebaclient!!!'
    4. 整个串算 MD5，转大写
"""

import hashlib
import json
import sys
import time
from urllib.parse import urlencode
from urllib.request import Request, urlopen

# ---------------------------------------------------------------- 基本参数

SECRET = "tiebaclient!!!"
BASE = "https://c.tieba.baidu.com"
UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
TIMEOUT = 15


# ---------------------------------------------------------------- 签名

def sign_params(params):
    """给参数签名，返回可以直接拼进 URL 的查询串。"""
    # 客户端固定参数，必须参与签名
    merged = {"client_type": "2", "client_version": "12.34.0.1", **params}

    # 1. 按 key 排序
    keys = sorted(merged.keys())
    # 2. 拼串
    raw = "".join(f"{k}={merged[k]}" for k in keys)
    # 3+4. 加盐算 MD5，转大写
    sign = hashlib.md5((raw + SECRET).encode("utf-8")).hexdigest().upper()

    merged["sign"] = sign
    return urlencode(merged)


# ---------------------------------------------------------------- 抓取

def fetch_json(path, params):
    """带签名请求一个接口，返回解析好的 dict。"""
    url = f"{BASE}{path}?{sign_params(params)}"
    req = Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urlopen(req, timeout=TIMEOUT) as resp:
        body = resp.read().decode("utf-8", errors="replace")
    return json.loads(body)


def get_threads(bar, pages=1, delay=1.2):
    """抓一个吧的帖子列表。pages=2 就是抓两页。"""
    threads = []
    for pn in range(1, pages + 1):
        data = fetch_json(
            "/c/f/frs/page",
            {
                "kw": bar,
                "pn": str(pn),
                "rn": "30",
                "st_type": "tb_frslist",
                "word": bar,
            },
        )

        if data.get("error_code"):
            raise RuntimeError(
                f"接口报错 error_code={data['error_code']} {data.get('error_msg', '')}"
            )

        # 注意：thread_list 在响应顶层，不是包在 data.data 里（踩过这个坑）
        for t in data.get("thread_list") or []:
            author = t.get("author") or {}
            threads.append(
                {
                    "tid": t.get("id"),
                    "title": (t.get("title") or "").strip(),
                    "author": author.get("name_show") or author.get("name") or "匿名",
                    "replies": t.get("reply_num") or 0,
                    "views": t.get("view_num") or 0,
                    "is_top": bool(t.get("is_top")),
                    "is_good": bool(t.get("is_good")),
                    "created": t.get("create_time") or 0,
                }
            )

        if pn < pages:
            time.sleep(delay)  # 礼貌间隔，别把人家打挂

    return threads


# ---------------------------------------------------------------- 输出

def fmt_time(ts):
    if not ts:
        return "??"
    return time.strftime("%m-%d %H:%M", time.localtime(ts))


def make_report(bar, threads, top=8):
    """把帖子列表变成一段能直接发给人的日报。"""
    # 置顶、精品单独标出来，其余按回复数排
    normal = [t for t in threads if not t["is_top"]]
    normal.sort(key=lambda t: t["replies"], reverse=True)

    today = time.strftime("%Y-%m-%d")
    lines = [f"【{bar}吧 · 热帖日报】{today}", ""]

    hot = normal[:top]
    if not hot:
        lines.append("今天没什么动静。")
        return "\n".join(lines)

    total_replies = sum(t["replies"] for t in threads)
    lines.append(f"共 {len(threads)} 帖，{total_replies} 条回复")
    lines.append("")

    for i, t in enumerate(hot, 1):
        flag = "精" if t["is_good"] else "  "
        star = "🔥" if t["replies"] >= 50 else ("＋" if t["replies"] >= 10 else "  ")
        lines.append(f"{i}. {flag}{star} {t['title']}")
        lines.append(f"      {t['replies']} 回复 / {t['views']} 浏览 · {t['author']} · {fmt_time(t['created'])}")

    return "\n".join(lines)


# ---------------------------------------------------------------- 入口

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return

    bar = args[0]
    top = 8
    pages = 1
    for a in sys.argv[1:]:
        if a.startswith("--top="):
            top = int(a.split("=", 1)[1])
        if a.startswith("--pages="):
            pages = int(a.split("=", 1)[1])

    print(f"抓取中：{bar}吧（{pages} 页）...", file=sys.stderr)
    threads = get_threads(bar, pages=pages)
    print(f"拿到 {len(threads)} 帖\n", file=sys.stderr)

    print(make_report(bar, threads, top=top))


if __name__ == "__main__":
    main()
