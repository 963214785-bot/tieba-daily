# -*- coding: utf-8 -*-
"""数据源框架 —— 把"抓哪个站"和"怎么排版"拆开

为什么要有这一层：
  写死的脚本 = 加一个站就要改代码、改代码就可能改坏别的源。
  抽象出 Source 之后，加源 = 加一个类 + 一行配置，互不影响。

两种源：
  TiebaSource  贴吧，走客户端 JSON 接口（需要签名）
  RssSource    RSS/Atom，通用 —— 任何提供 RSS 的网站都能直接加

配置放 sources.json（见 sources.example.json），不写在代码里。
"""

import hashlib
import json
import os
import socket
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlencode
from urllib.request import Request, urlopen

# ---------------------------------------------------------------- IPv4 优先
#
# 踩过的坑：某些域名有 AAAA 记录，但机器没有 IPv6 出网路由，
# 结果报 "Network is unreachable" 而不是回退到 IPv4。
# 这里把 getaddrinfo 的结果重新排序，IPv4 放前面 —— 只是排序，不丢地址，
# 所以 IPv4 不通时会照常回落到 IPv6。
if os.getenv("PREFER_IPV4", "1") == "1":
    _orig_gai = socket.getaddrinfo

    def _gai_prefer_v4(host, port, family=0, type=0, proto=0, flags=0):
        res = _orig_gai(host, port, family, type, proto, flags)
        v4 = [r for r in res if r[0] == socket.AF_INET]
        v6 = [r for r in res if r[0] == socket.AF_INET6]
        return (v4 + v6) if v4 else res

    socket.getaddrinfo = _gai_prefer_v4

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
TIMEOUT = 20
RETRIES = int(os.getenv("RETRIES", "3"))
BACKOFF = float(os.getenv("BACKOFF", "1.0"))


def http_get(url, headers=None, timeout=TIMEOUT):
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    req = Request(url, headers=h)
    with urlopen(req, timeout=timeout) as r:
        return r.read()


def with_retry(fn, label, log):
    """指数退避重试：1s → 2s → 4s。

    贴吧这种接口偶尔抖一下（超时、空响应）是常态。
    一次失败就放弃 = 一次抖动毁掉一整天。
    """
    last = None
    for attempt in range(1, RETRIES + 1):
        try:
            result = fn()
            if attempt > 1:
                log(f"    {label} 第 {attempt} 次尝试成功")
            return result
        except Exception as e:
            last = e
            log(f"    {label} 第 {attempt}/{RETRIES} 次失败: "
                f"{type(e).__name__}: {str(e)[:80]}")
            if attempt < RETRIES:
                time.sleep(BACKOFF * (2 ** (attempt - 1)))
    raise RuntimeError(f"{RETRIES} 次都失败: {type(last).__name__}: {last}")


# ---------------------------------------------------------------- 数据

class Item:
    """所有源统一成这一个结构，排版层就不用关心来源了。"""
    __slots__ = ("title", "url", "author", "hot", "extra")

    def __init__(self, title, url="", author="", hot=0, **extra):
        self.title = (title or "").strip()
        self.url = url
        self.author = author or "匿名"
        self.hot = hot            # 热度：贴吧是回复数，RSS 是 0
        self.extra = extra


# ---------------------------------------------------------------- 基类

class Source:
    kind = "base"
    marker = "·"

    def __init__(self, name, top=6, **opts):
        self.name = name
        self.top = top
        self.opts = opts

    def fetch(self):
        raise NotImplementedError

    def header(self):
        return f"【{self.name} · 热帖】{time.strftime('%m-%d')}"

    def line(self, i, it):
        return [f"{i}. {it.title}"]

    def render(self, items, log):
        """默认排版：标题 + 按热度排前 N 条。"""
        ranked = sorted(items, key=lambda x: x.hot, reverse=True)[: self.top]
        lines = [self.header()]
        if not ranked:
            lines.append("今天没什么动静。")
            return "\n".join(lines)
        lines.append(f"共 {len(items)} 条")
        for i, it in enumerate(ranked, 1):
            lines.extend(self.line(i, it))
        return "\n".join(lines)


# ---------------------------------------------------------------- 贴吧

class TiebaSource(Source):
    kind = "tieba"
    SECRET = "tiebaclient!!!"
    BASE = "https://c.tieba.baidu.com"

    def __init__(self, name=None, top=6, bar=None, **opts):
        super().__init__(name or bar, top, bar=bar, **opts)
        self.bar = bar or name

    def header(self):
        return f"【{self.bar}吧 · 热帖日报】{time.strftime('%m-%d')}"

    def _sign(self, params):
        merged = {"client_type": "2", "client_version": "12.34.0.1", **params}
        raw = "".join(f"{k}={merged[k]}" for k in sorted(merged))
        merged["sign"] = hashlib.md5(
            (raw + self.SECRET).encode("utf-8")).hexdigest().upper()
        return urlencode(merged)

    def _fetch_once(self):
        params = {"kw": self.bar, "pn": "1", "rn": "30",
                  "st_type": "tb_frslist", "word": self.bar}
        url = f"{self.BASE}/c/f/frs/page?{self._sign(params)}"
        data = json.loads(http_get(url).decode("utf-8", "replace"))
        if data.get("error_code"):
            raise RuntimeError(f"error_code={data['error_code']}")

        # thread_list 在响应顶层，不在 data.data 里（踩过的坑）
        out = []
        for t in data.get("thread_list") or []:
            if t.get("is_top"):
                continue
            a = t.get("author") or {}
            tid = t.get("id") or t.get("tid")
            out.append(Item(
                title=t.get("title"),
                # 有 tid 就能拼出帖子地址，Excel 里可以直接点开
                url=f"https://tieba.baidu.com/p/{tid}" if tid else "",
                author=a.get("name_show") or a.get("name"),
                hot=t.get("reply_num") or 0,
                views=t.get("view_num") or 0,
            ))
        if not out:
            raise RuntimeError("返回 0 帖（可能被限流）")
        return out

    def fetch(self):
        return with_retry(self._fetch_once, f"{self.bar}吧", log=_log)

    def line(self, i, it):
        mark = "🔥" if it.hot >= 50 else ("＋" if it.hot >= 10 else "·")
        return [f"{i}.{mark} {it.title}",
                f"   {it.hot}回复 / {it.extra.get('views', 0)}浏览 · {it.author}"]


# ---------------------------------------------------------------- RSS

class RssSource(Source):
    """RSS 2.0 和 Atom 都能吃。

    这是"零维护加源"的关键：绝大多数站点都提供 RSS，
    而且 RSS 是最不容易被封的接口（它本来就是给程序读的）。
    """
    kind = "rss"

    def __init__(self, name=None, top=5, url=None, **opts):
        super().__init__(name or url, top, url=url, **opts)
        self.url = url

    def header(self):
        return f"【{self.name} · 最新】{time.strftime('%m-%d')}"

    def _fetch_once(self):
        raw = http_get(self.url, headers={"Accept": "application/rss+xml, application/xml, text/xml"})
        root = ET.fromstring(raw)

        out = []
        # RSS 2.0: <rss><channel><item>
        for it in root.iter("item"):
            out.append(Item(
                title=_text(it, "title"),
                url=_text(it, "link"),
                author=_text(it, "author") or _text(it, "dc:creator"),
            ))
        # Atom: <feed><entry>
        if not out:
            for it in root.iter("{http://www.w3.org/2005/Atom}entry"):
                link = ""
                for ln in it.findall("{http://www.w3.org/2005/Atom}link"):
                    if ln.get("rel") in (None, "alternate"):
                        link = ln.get("href") or ""
                        break
                out.append(Item(
                    title=it.findtext("{http://www.w3.org/2005/Atom}title"),
                    url=link,
                    author=it.findtext("{http://www.w3.org/2005/Atom}author"
                                       "/{http://www.w3.org/2005/Atom}name"),
                ))
        if not out:
            raise RuntimeError("没解析出任何条目（可能不是 RSS/Atom）")
        return out

    def fetch(self):
        return with_retry(self._fetch_once, self.name, log=_log)

    def render(self, items, log):
        """RSS 没有"热度"，按源给的原顺序取前 N 条。"""
        picked = items[: self.top]
        lines = [self.header()]
        if not picked:
            lines.append("今天没什么更新。")
            return "\n".join(lines)
        lines.append(f"共 {len(items)} 条")
        for i, it in enumerate(picked, 1):
            lines.append(f"{i}. {it.title}")
            if it.author and it.author != "匿名":
                lines.append(f"   {it.author}")
        return "\n".join(lines)


def _text(node, tag):
    """RSS 里 tag 可能带命名空间（dc:creator），找不到就返回空。"""
    v = node.findtext(tag)
    if v:
        return v.strip()
    for child in node:
        if child.tag.split("}")[-1] == tag.split(":")[-1] and child.text:
            return child.text.strip()
    return ""


# ---------------------------------------------------------------- 装配

REGISTRY = {
    "tieba": TiebaSource,
    "rss": RssSource,
}

_log = lambda msg: print(msg, flush=True)   # 装配前用一个兜底


def load_sources(path=None, fallback_bars="", log=None, default_top=6):
    """从 sources.json 读配置；没有文件就退回 BARS 环境变量（兼容旧配置）。

    配置里没写 top 的，统一用 default_top。
    """
    global _log
    if log:
        _log = log

    path = path or os.getenv("SOURCES_FILE", "/app/sources.json")

    if path and os.path.exists(path):
        with open(path, encoding="utf-8-sig") as f:
            conf = json.load(f)
        srcs = []
        for c in conf:
            c = dict(c)
            c.setdefault("top", default_top)     # 没写就用全局默认
            kind = (c.get("type") or "").lower()
            cls = REGISTRY.get(kind)
            if not cls:
                _log(f"  [warn] 不认识的数据源类型 {kind}，跳过")
                continue
            try:
                srcs.append(cls(**c))
            except Exception as e:
                _log(f"  [warn] 配置有问题 {c}: {e}")
        _log(f"  从 {path} 读到 {len(srcs)} 个数据源")
        return srcs

    # 兼容：没有配置文件就走老的 BARS
    bars = [b.strip() for b in (fallback_bars or os.getenv("BARS", "")).split(",") if b.strip()]
    _log(f"  没有 sources.json，退回 BARS 模式（{len(bars)} 个吧）")
    return [TiebaSource(bar=b, top=default_top) for b in bars]
