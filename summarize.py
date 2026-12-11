# -*- coding: utf-8 -*-
"""AI 摘要 —— 让日报开头有一句人话

先说清楚这里在防什么：
  成本不是问题（一次摘要约 0.002 元）。问题是**车轱辘话**——
  模型很爱写"今日 AI 讨论热度持续攀升""网友们各抒己见"这种
  谁都能猜到、看了等于没看的话。

所以三件事必须做到：
  1. 给它昨天的数据做对比 —— 只说"变了什么"，没变就明说没有
  2. 严厉的提示词 —— 禁排比、禁总结套话、禁"值得关注"
  3. 结果缓存 —— 同样的输入不重复花钱，也不重复犯错

另外：**摘要失败绝不能让日报挂掉**。没摘要就出无摘要版，
日报的价值 95% 在数据本身，摘要是锦上添花。
"""

import hashlib
import json
import os
import time
from urllib.request import Request, urlopen

API_URL = os.getenv("SUMMARY_API_URL", "https://api.deepseek.com/chat/completions")
API_KEY = os.getenv("SUMMARY_API_KEY", "")
MODEL = os.getenv("SUMMARY_MODEL", "deepseek-chat")
ENABLED = os.getenv("SUMMARY", "auto").strip().lower()      # auto / on / off
PER_SOURCE = int(os.getenv("SUMMARY_PER_SOURCE", "6"))      # 每个源送几条标题
MAX_OUT = int(os.getenv("SUMMARY_MAX_TOKENS", "400"))
TIMEOUT = int(os.getenv("SUMMARY_TIMEOUT", "60"))

# 历史目录（放每天抓到的原始条目，给"和昨天比"用）
HISTORY_DIR = "history"


# ---------------------------------------------------------------- 历史

def _hist_path(out_dir, day):
    return os.path.join(out_dir, HISTORY_DIR, f"{day}.json")


def load_history(out_dir, day):
    """读某天的历史条目。没有就返回 None（第一天跑的时候就是这样）。"""
    p = _hist_path(out_dir, day)
    if not os.path.exists(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def save_history(out_dir, day, blocks):
    """把当天条目落成 json，明天用得上。

    结构尽量平：{源名: [{标题, 热度}...]}
    """
    os.makedirs(os.path.join(out_dir, HISTORY_DIR), exist_ok=True)
    data = {}
    for name, ok, items, err in blocks:
        if not ok:
            continue
        data[name] = [
            {"t": it.title, "h": it.hot or 0} for it in items
        ]
    p = _hist_path(out_dir, day)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, p)
    return p


def yesterday_of(day):
    """'2026-12-11' → '2026-12-10'"""
    t = time.mktime(time.strptime(day, "%Y-%m-%d"))
    return time.strftime("%Y-%m-%d", time.localtime(t - 86400))


# ---------------------------------------------------------------- 提示词

SYSTEM = """你是一个帮人省时间的助手，负责写一句「今天有什么值得知道的」。

硬性要求：
1. **只讲今天出现了什么、和昨天比变了什么**。没说的事不要编。
2. 如果有话题今天突然热起来（热度明显涨、或者多条相关），点出来。
3. **如果今天和昨天没什么实质区别，就直接说「今天没什么新的」并说明哪个老话题还在占坑。不要为了凑字数硬写。**
4. 不要写「热度持续攀升」「引发广泛讨论」「各抒己见」「值得关注」「反映出」这类套话。
5. 不要排比，不要小标题，不要分点。就是一段话。
6. 写 120 字以内。超过就是失败。
7. 用普通话，像跟朋友说话。可以用「有人说」「这条挺有意思」这种语气。

只输出摘要正文，不要任何前后缀。"""


def build_user_prompt(today_blocks, yday_data):
    """把今天和昨天拼成一段对比材料。只送标题，不送正文。"""
    lines = []

    lines.append("==== 今天 ====")
    for name, ok, items, err in today_blocks:
        if not ok:
            lines.append(f"【{name}】抓取失败")
            continue
        top = sorted(items, key=lambda x: x.hot or 0, reverse=True)[:PER_SOURCE]
        lines.append(f"【{name}】{len(items)} 条，热度前 {len(top)}：")
        for it in top:
            lines.append(f"  - {it.title}（{it.hot or 0}）")

    if yday_data:
        lines.append("")
        lines.append("==== 昨天（用来对比，不要照抄）====")
        for name, items in yday_data.items():
            top = sorted(items, key=lambda x: x.get("h", 0), reverse=True)[:PER_SOURCE]
            if not top:
                continue
            lines.append(f"【{name}】")
            for it in top:
                lines.append(f"  - {it['t']}（{it.get('h', 0)}）")
    else:
        lines.append("")
        lines.append("（没有昨天的数据，这是第一次跑，只讲今天。）")

    return "\n".join(lines)


# ---------------------------------------------------------------- 调用

def _call(prompt):
    """调 OpenAI 兼容接口。失败抛异常，由上层兜底。"""
    body = json.dumps({
        "model": MODEL,
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": MAX_OUT,
        "temperature": 0.3,        # 低温度，少发挥
        "stream": False,
    }, ensure_ascii=False).encode("utf-8")

    req = Request(
        API_URL,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {API_KEY}",
        },
        method="POST",
    )
    with urlopen(req, timeout=TIMEOUT) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))

    text = (data.get("choices") or [{}])[0].get("message", {}).get("content", "")
    usage = data.get("usage") or {}
    return text.strip(), usage


# ---------------------------------------------------------------- 缓存

def _cache_path(out_dir, key):
    return os.path.join(out_dir, "cache", f"summary-{key}.txt")


def _cache_get(out_dir, key):
    p = _cache_path(out_dir, key)
    if os.path.exists(p):
        try:
            with open(p, encoding="utf-8") as f:
                return f.read().strip()
        except Exception:
            return None
    return None


def _cache_put(out_dir, key, text):
    d = os.path.join(out_dir, "cache")
    os.makedirs(d, exist_ok=True)
    with open(_cache_path(out_dir, key), "w", encoding="utf-8") as f:
        f.write(text)


# ---------------------------------------------------------------- 入口

def summarize(day, blocks, out_dir, log=print):
    """生成摘要。永远返回字符串（失败返回空串），永远不抛异常。"""
    mode = ENABLED

    if mode == "off":
        return ""
    if mode == "auto" and not API_KEY:
        log("  [ai] 跳过：没配 SUMMARY_API_KEY")
        return ""
    if not API_KEY:
        log("  [ai] 跳过：SUMMARY 开了但没 key")
        return ""

    # 缓存 key：按【日期 + 数据源】算，不按具体标题算。
    #
    # 为什么不用标题？踩过：贴吧数据是活的，回复数在涨、新帖在冒，
    # 同一小时内跑两次，标题列表就不一样了，内容 hash 必然变，
    # 缓存永远打不中，等于没缓存。
    #
    # 按天缓存后的取舍（明确写下来，免得以后有人以为是 bug）：
    #   同一天重跑多少次都只调一次 API —— 省钱了
    #   但当天数据更新后摘要不会自动刷新 —— 接受
    # 因为日报摘要本来就是"今天早上的印象"，不需要实时。
    # 真要重算：删掉 output/cache/summary-*.txt 再跑。
    yday_date = yesterday_of(day)
    raw_key = json.dumps(
        [day, yday_date, [n for n, ok, items, _ in blocks if ok]],
        ensure_ascii=False,
    )
    key = hashlib.md5(raw_key.encode("utf-8")).hexdigest()[:16]

    cached = _cache_get(out_dir, key)
    if cached:
        log(f"  [ai] 命中缓存 {key}（同一天不重复花钱）")
        return cached

    # 昨天的数据只用来做对比，调 API 之前才读
    yday = load_history(out_dir, yday_date)
    prompt = build_user_prompt(blocks, yday)
    log(f"  [ai] 请求 {MODEL}（输入 {len(prompt)} 字，"
        f"昨天数据{'有' if yday else '无'}）")

    try:
        t0 = time.time()
        text, usage = _call(prompt)
        dt = time.time() - t0
        if not text:
            log("  [ai] 模型返回空，跳过")
            return ""
        # 超长截断（模型偶尔不听 120 字的要求）
        if len(text) > 300:
            text = text[:300] + "…"
        _cache_put(out_dir, key, text)
        in_tok = usage.get("prompt_tokens", 0)
        out_tok = usage.get("completion_tokens", 0)
        log(f"  [ai] 完成 {dt:.1f}s  输入 {in_tok} tok / 输出 {out_tok} tok")
        return text
    except Exception as e:
        # 摘要挂了不影响日报
        log(f"  [ai] 失败（不影响日报）：{type(e).__name__}: {str(e)[:150]}")
        return ""


def format_block(text):
    """把摘要包成日报开头那一段。没摘要就返回空串。"""
    if not text:
        return ""
    return f"◆ 今天怎么样\n{text}\n"
