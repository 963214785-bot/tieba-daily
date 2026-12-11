# -*- coding: utf-8 -*-
"""贴吧日报 v4 —— 数据源可插拔

v3 → v4 改了什么：
  抓取逻辑搬到 sources.py，这里只管"跑、存、报"。
  加数据源现在只要改 sources.json，不用碰这个文件。

环境变量见 docker-compose.yml / .env.example
"""

import html as html_mod
import json
import os
import time

import sources as src_mod

OUT_DIR = os.getenv("OUT_DIR", "/app/output")
TOP_N = int(os.getenv("TOP_N", "6"))
BARS = os.getenv("BARS", "大肥鱼,deepseek")

HEALTH_PATH_NAME = "health.json"


def _p(name):
    return os.path.join(OUT_DIR, name)


def log(msg):
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        os.makedirs(OUT_DIR, exist_ok=True)
        with open(_p("run.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------- 健康

def load_health():
    try:
        with open(_p(HEALTH_PATH_NAME), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_health(h):
    tmp = _p(HEALTH_PATH_NAME) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(h, f, ensure_ascii=False, indent=1)
    os.replace(tmp, _p(HEALTH_PATH_NAME))


def age_hours(iso):
    if not iso:
        return None
    try:
        t = time.mktime(time.strptime(iso, "%Y-%m-%d %H:%M:%S"))
        return (time.time() - t) / 3600.0
    except Exception:
        return None


# ---------------------------------------------------------------- 网页

PAGE = """<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>贴吧日报</title>
<style>
 body{{margin:0;background:#05070d;color:#e8edf5;
      font:15px/1.75 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}}
 .bar{{padding:9px 18px;font-size:13px;font-weight:600;letter-spacing:.3px}}
 .ok{{background:#0d3a28;color:#7ee2b0}}
 .warn{{background:#3d3210;color:#ffd27a}}
 .bad{{background:#3d1618;color:#ff9a9e}}
 .wrap{{max-width:720px;margin:0 auto;padding:18px}}
 h1{{font-size:17px;margin:0 0 12px;letter-spacing:.5px}}
 pre{{background:#121722;border:1px solid #232b3a;border-radius:14px;
      padding:16px;white-space:pre-wrap;word-break:break-word;margin:0;
      font-size:14px;line-height:1.8;color:#dfe7f2}}
</style></head><body>
<div class="bar {cls}">{bar_text}</div>
<div class="wrap"><h1>贴吧日报</h1><pre>{body}</pre></div>
</body></html>
"""


def write_page(report, health):
    """健康条的颜色就是"要不要信这份数据"的答案。

      全成功       绿
      部分源失败   黄（数据能用，但缺了一块 —— 这个最容易被忽略）
      全军覆没     红
    """
    fresh_iso = health.get("last_success") or ""
    age = age_hours(fresh_iso)
    bars = health.get("bars") or {}
    bad = [b for b, v in bars.items() if not v.get("ok")]
    ok_count = health.get("ok_count", 0)
    total = health.get("total_bars", len(bars))

    if not health.get("ok", True):
        cls, text = "bad", f"✕ 本轮全部数据源失败 · 最后成功 {fresh_iso or '无'}"
    elif bad:
        cls, text = "warn", (f"⚠️ {len(bad)} 个源失败："
                             f"{'、'.join(bad)} · 数据时间 {fresh_iso}")
    elif age is None:
        cls, text = "warn", "⚠️ 没有成功记录"
    elif age < 26:
        cls, text = "ok", f"✓ 数据正常 · 更新于 {fresh_iso} · {ok_count}/{total}"
    elif age < 50:
        cls, text = "warn", f"⚠️ 数据偏旧（{age:.0f} 小时前）· 最后成功 {fresh_iso}"
    else:
        cls, text = "bad", f"✕ 数据过期（{age:.0f} 小时前）· 最后成功 {fresh_iso}"

    page = PAGE.format(cls=cls, bar_text=text, body=html_mod.escape(report))
    with open(_p("index.html"), "w", encoding="utf-8") as f:
        f.write(page)


# ---------------------------------------------------------------- 入口

def run_once():
    os.makedirs(OUT_DIR, exist_ok=True)
    started = time.strftime("%Y-%m-%d %H:%M:%S")

    srcs = src_mod.load_sources(fallback_bars=BARS, log=log, default_top=TOP_N)
    log(f"开始抓取：{len(srcs)} 个数据源")

    text_blocks, data_blocks = [], []
    status = {}
    for s in srcs:
        try:
            items = s.fetch()
            text_blocks.append(s.render(items, log=log))
            data_blocks.append((s.name, True, items, ""))
            status[s.name] = {"ok": True, "count": len(items)}
            log(f"  [ok] {s.name} {len(items)} 条")
        except Exception as e:
            msg = f"【{s.name}】抓取失败：{e}"
            text_blocks.append(msg)
            data_blocks.append((s.name, False, [], str(e)))
            status[s.name] = {"ok": False, "count": 0, "error": str(e)[:200]}
            log(f"  [fail] {s.name}: {str(e)[:120]}")
        time.sleep(1.5)      # 源之间停一下，别像在攻击

    report = "\n\n".join(text_blocks)

    # 先把今天的条目存成历史，明天摘要要用它做对比
    day = time.strftime("%Y-%m-%d")
    try:
        import summarize
        p = summarize.save_history(OUT_DIR, day, data_blocks)
        log(f"  [hist] 已存 {os.path.basename(p)}")
    except Exception as e:
        log(f"  [hist] 存历史失败（不影响日报）：{type(e).__name__}: {e}")

    # 落库。帖子从这一刻开始有了身份，跨天才能算趋势。
    # 跟其他附属功能一样的规矩：挂了不影响日报。
    try:
        import db
        st = db.save_run(day, data_blocks, started_at=started)
        log(f"  [db] run #{st['run_id']} · {st['sources']} 个源 · "
            f"新增 {st['new']} 条 / 更新 {st['updated']} 条")
    except Exception as e:
        log(f"  [db] 落库失败（不影响日报）：{type(e).__name__}: {e}")

    # AI 摘要。失败返回空串，日报照出。
    ai_text = ""
    try:
        import summarize
        ai_text = summarize.summarize(day, data_blocks, OUT_DIR, log=log)
        if ai_text:
            report = summarize.format_block(ai_text) + "\n" + report
    except Exception as e:
        log(f"  [ai] 异常（不影响日报）：{type(e).__name__}: {e}")
    ok_count = sum(1 for v in status.values() if v["ok"])
    overall_ok = ok_count > 0
    finished = time.strftime("%Y-%m-%d %H:%M:%S")

    old = load_health()
    health = {
        "last_run": started,
        "last_finished": finished,
        "last_success": finished if overall_ok else old.get("last_success", ""),
        "ok": overall_ok,
        "consecutive_failures": 0 if overall_ok else int(old.get("consecutive_failures", 0)) + 1,
        "bars": status,
        "ok_count": ok_count,
        "total_bars": len(srcs),
    }

    day_path = _p(f"daily-{time.strftime('%Y%m%d')}.txt")
    for target in (day_path, _p("latest.txt")):
        with open(target, "w", encoding="utf-8") as f:
            f.write(report)

    # Excel 交付形态。openpyxl 缺了也不能让整个日报挂掉 —— 降级成只有 txt。
    xlsx_path = _p(f"daily-{time.strftime('%Y%m%d')}.xlsx")
    try:
        import shutil

        import export
        export.write_xlsx(xlsx_path, time.strftime("%Y-%m-%d"), data_blocks,
                          summary=ai_text)
        shutil.copyfile(xlsx_path, _p("latest.xlsx"))
        size_kb = os.path.getsize(xlsx_path) / 1024
        log(f"  [xlsx] 已生成 daily-{time.strftime('%Y%m%d')}.xlsx（{size_kb:.1f} KB）")
    except ImportError as e:
        log(f"  [xlsx] 跳过：缺少依赖 {e}")
    except Exception as e:
        log(f"  [xlsx] 生成失败（不影响 txt）：{type(e).__name__}: {e}")

    save_health(health)
    write_page(report, health)

    log(f"  结果 {ok_count}/{len(srcs)} 个源成功，共 {len(report)} 字，"
        f"连续失败 {health['consecutive_failures']} 次")
    return health
