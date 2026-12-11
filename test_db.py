# -*- coding: utf-8 -*-
"""db.py 自测 —— 造两天数据，验证落库/趋势/涨榜都对。

不用真网络，纯本地跑。
"""
import os
import sys
import tempfile

# Windows 控制台默认 GBK，打 ✓/✗ 会崩 —— 强制 utf-8 输出
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import db
from sources import Item


def mk(title, url, hot, views=0):
    return Item(title=title, url=url, author="测试", hot=hot, views=views)


def main():
    tmp = tempfile.mkdtemp()
    path = os.path.join(tmp, "test.db")
    print("库文件:", path)

    # 第一天
    day1 = [
        ("大肥鱼", True, [
            mk("帖子A", "https://tieba.baidu.com/p/1001", 100, 5000),
            mk("帖子B", "https://tieba.baidu.com/p/1002", 50, 2000),
            mk("帖子C", "https://tieba.baidu.com/p/1003", 10, 300),
        ], ""),
        ("deepseek", True, [
            mk("新闻X", "https://tieba.baidu.com/p/2001", 200, 9000),
        ], ""),
    ]
    st = db.save_run("2026-12-10", day1, path=path)
    print(f"第1天: run#{st['run_id']} {st['sources']}源 "
          f"新增{st['new']} 更新{st['updated']}")

    # 第二天：A 涨了，C 没了，多一个 D
    day2 = [
        ("大肥鱼", True, [
            mk("帖子A", "https://tieba.baidu.com/p/1001", 300, 12000),
            mk("帖子B", "https://tieba.baidu.com/p/1002", 45, 2100),
            mk("帖子D", "https://tieba.baidu.com/p/1004", 20, 800),
        ], ""),
        ("deepseek", False, [], "timeout"),   # 挂一个源
    ]
    st = db.save_run("2026-12-11", day2, path=path)
    print(f"第2天: run#{st['run_id']} {st['sources']}源 "
          f"新增{st['new']} 更新{st['updated']}")

    # 同一天重跑：热度变了，应该更新不新增
    day2b = [
        ("大肥鱼", True, [
            mk("帖子A", "https://tieba.baidu.com/p/1001", 350, 13000),
        ], ""),
    ]
    st = db.save_run("2026-12-11", day2b, path=path)
    print(f"重跑:   run#{st['run_id']} 新增{st['new']} 更新{st['updated']}"
          f"  ← 应该是 0 新增 / 1 更新")

    print("\n=== stats ===")
    s = db.stats(path)
    print(f"跨度 {s['from']} ~ {s['to']}，总 {s['total_items']} 条，"
          f"跑过 {s['total_runs']} 轮")
    for d in s["days"]:
        print(f"  {d['day']}  {d['n']} 条  {d['srcs']} 源  "
              f"总热度 {d['total_hot']}  最高 {d['max_hot']}")

    print("\n=== trend（帖子A 跨天）===")
    rows = db.trend(url="https://tieba.baidu.com/p/1001", path=path)
    for r in rows:
        print(f"  {r['day']}  热度 {r['hot']}  浏览 {r['views']}  "
              f"排名 {r['rank']}  [{r['source']}]")

    print("\n=== rising（涨得最猛的）===")
    for r in db.rising(path=path):
        print(f"  +{r['gain']}  {r['hot_from']} → {r['hot_to']}  {r['title']}")

    print("\n=== search ===")
    for r in db.search("帖子", path=path):
        print(f"  {r['day']}  {r['hot']:>4}  {r['title']}  [{r['source']}]")

    # 断言：正确的样子
    print("\n=== 断言 ===")
    ok = True

    # 帖子A 两条记录（两天各一条），不是三条（重跑该覆盖）
    a_rows = [r for r in db.trend(url="https://tieba.baidu.com/p/1001", path=path)]
    if len(a_rows) != 2:
        print(f"  ✗ 帖子A 应该有 2 天记录，实际 {len(a_rows)}"); ok = False
    else:
        print(f"  ✓ 帖子A 跨天 2 条记录（重跑没长出重复行）")

    # 重跑后的热度应该是 350
    if a_rows and a_rows[-1]["hot"] != 350:
        print(f"  ✗ 帖子A 今天热度应该是 350，实际 {a_rows[-1]['hot']}"); ok = False
    else:
        print(f"  ✓ 帖子A 今天热度 350（重跑覆盖成功）")

    # rising 应该只有 A 有涨幅（A: 100→350）
    ris = db.rising(path=path)
    if not ris or ris[0]["title"] != "帖子A":
        print(f"  ✗ rising 第一条应该是帖子A"); ok = False
    else:
        print(f"  ✓ rising 榜首 帖子A，涨 {ris[0]['gain']}")

    # 帖子C 只出现在第一天
    c = db.search("帖子C", path=path)
    if len(c) != 1 or c[0]["day"] != "2026-12-10":
        print(f"  ✗ 帖子C 应该只有 12-10 一条"); ok = False
    else:
        print(f"  ✓ 帖子C 只在 12-10")

    # 挂掉的源不该有记录
    s2 = db.stats(path)
    for d in s2["days"]:
        if d["day"] == "2026-12-11" and d["srcs"] != 1:
            print(f"  ✗ 12-11 只该有 1 个源，实际 {d['srcs']}"); ok = False
    print(f"  ✓ 挂掉的源没写进库")

    print("\n结果:", "全过" if ok else "有失败")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
