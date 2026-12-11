# -*- coding: utf-8 -*-
"""贴吧日报 · 数据层

为什么要有这一层：
  之前每天的数据只活在一个 txt 和一个 xlsx 里，看完就没了。
  问「这个话题是怎么火起来的」「哪个吧在涨」——答不出来，
  因为历史数据没有身份：同一个帖子在不同天是两条孤立记录。

落库之后，帖子有了 uid（tid），跨天能连起来：
    SELECT day, hot FROM item WHERE uid='123' ORDER BY day;
  这条线就是趋势。

为什么用 SQLite 不是 Postgres：
  单机、单写、每天几十行。Postgres 要吃掉 150-250MB 内存，
  而宿主机只有 1.7G。这个场景 SQLite 是正确选择，不是妥协。
  等要做多机/多人实时查询时再换，那时候数据模型也不用改。

表：
  source  数据源
  run     每次抓取（跑了几轮、成功几源）
  item    条目（核心，按 day+source+uid 唯一）

关键字段：
  uid        帖子身份。有 tid 用 tid，没有就用标题 hash。
  first_seen 这个帖子在库里最早出现的日期
  last_seen  最近一次被看到
"""

import hashlib
import json
import os
import sqlite3
import time

OUT_DIR = os.getenv("OUT_DIR", "/app/output")
DB_PATH = os.getenv("DB_PATH", os.path.join(OUT_DIR, "tieba.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS source (
    id   INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT UNIQUE NOT NULL,
    kind TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS run (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    day         TEXT NOT NULL,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    ok_count    INTEGER DEFAULT 0,
    total_count INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS item (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    day        TEXT NOT NULL,
    source_id  INTEGER NOT NULL REFERENCES source(id),
    uid        TEXT NOT NULL,
    title      TEXT NOT NULL,
    url        TEXT DEFAULT '',
    author     TEXT DEFAULT '',
    hot        INTEGER DEFAULT 0,
    views      INTEGER DEFAULT 0,
    rank       INTEGER DEFAULT 0,
    extra      TEXT DEFAULT '{}',
    first_seen TEXT NOT NULL,
    last_seen  TEXT NOT NULL,
    UNIQUE(day, source_id, uid)
);

CREATE INDEX IF NOT EXISTS idx_item_uid    ON item(uid, day);
CREATE INDEX IF NOT EXISTS idx_item_day    ON item(day);
CREATE INDEX IF NOT EXISTS idx_item_source ON item(source_id, day);
"""


# ---------------------------------------------------------------- 连接

def connect(path=None):
    p = path or DB_PATH
    os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
    conn = sqlite3.connect(p, timeout=15)
    conn.row_factory = sqlite3.Row
    # WAL：读的时候不挡写，网页/CLI 查库时后台还能正常跑
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=FULL")   # 数据比速度重要
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init(path=None):
    conn = connect(path)
    with conn:
        conn.executescript(SCHEMA)
    conn.close()
    return path or DB_PATH


# ---------------------------------------------------------------- 写入

def _uid(item):
    """帖子身份。

    优先用 URL（贴吧里是 /p/<tid>），因为它跨天不变。
    RSS 条目没有稳定 id，退回标题 hash —— 标题改了就算新条目，
    这个取舍认了：总比把两条不相干的帖子当成同一条强。
    """
    if item.url:
        return "u:" + item.url.rstrip("/").rsplit("/", 1)[-1]
    return "h:" + hashlib.md5(item.title.encode("utf-8")).hexdigest()[:16]


def _ensure_source(conn, name, kind):
    row = conn.execute("SELECT id FROM source WHERE name=?", (name,)).fetchone()
    if row:
        return row["id"]
    cur = conn.execute("INSERT INTO source(name, kind) VALUES(?,?)", (name, kind))
    return cur.lastrowid


def save_run(day, data_blocks, started_at=None, finished_at=None, path=None):
    """把一轮抓取的全部条目写进库。

    data_blocks 的结构跟 daily.py 里一致：
        [(源名, ok, [Item...], 错误信息), ...]

    幂等：同一天重跑会更新热度，不会长出重复行。
    （贴吧数据是活的，一天内回复数在涨，重跑应该反映最新值。）

    永远不抛异常 —— 跟其他附属功能一样，落库挂了不能影响日报。
    """
    started_at = started_at or time.strftime("%Y-%m-%d %H:%M:%S")
    finished_at = finished_at or time.strftime("%Y-%m-%d %H:%M:%S")

    conn = connect(path)
    # 幂等建表 —— 第一次跑自动建，不用人先跑 init
    conn.executescript(SCHEMA)
    stats = {"run_id": None, "new": 0, "updated": 0, "sources": 0}
    try:
        with conn:
            ok_count = sum(1 for _, ok, _, _ in data_blocks if ok)
            cur = conn.execute(
                "INSERT INTO run(day, started_at, finished_at, ok_count, total_count) "
                "VALUES(?,?,?,?,?)",
                (day, started_at, finished_at, ok_count, len(data_blocks)),
            )
            run_id = cur.lastrowid
            stats["run_id"] = run_id

            for name, ok, items, _err in data_blocks:
                if not ok or not items:
                    continue
                stats["sources"] += 1
                sid = _ensure_source(conn, name, "")

                # 按热度排名，rank 从 1 开始
                ranked = sorted(items, key=lambda x: x.hot, reverse=True)
                for i, it in enumerate(ranked, 1):
                    uid = _uid(it)
                    extra = json.dumps(it.extra, ensure_ascii=False) if it.extra else "{}"
                    # 一条查询问两件事：这个 uid 最早哪天出现 + 今天这条在不在
                    row = conn.execute(
                        """SELECT (SELECT MIN(first_seen) FROM item WHERE uid=?) AS fs,
                                  (SELECT 1 FROM item
                                    WHERE day=? AND source_id=? AND uid=?) AS today""",
                        (uid, day, sid, uid),
                    ).fetchone()
                    first_seen = row["fs"] or day
                    is_new = row["today"] is None

                    conn.execute(
                        """INSERT INTO item(day, source_id, uid, title, url, author,
                                            hot, views, rank, extra, first_seen, last_seen)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
                           ON CONFLICT(day, source_id, uid) DO UPDATE SET
                               title      = excluded.title,
                               url        = excluded.url,
                               author     = excluded.author,
                               hot        = excluded.hot,
                               views      = excluded.views,
                               rank       = excluded.rank,
                               extra      = excluded.extra,
                               last_seen  = excluded.last_seen""",
                        (day, sid, uid, it.title, it.url, it.author,
                         int(it.hot or 0), int(it.extra.get("views", 0) or 0),
                         i, extra, first_seen, finished_at),
                    )
                    if is_new:
                        stats["new"] += 1
                    else:
                        stats["updated"] += 1
    finally:
        conn.close()
    return stats


# ---------------------------------------------------------------- 查询

def stats(path=None, days=30):
    """每天多少条、多少源、平均热度。给"数据在不在涨"用。"""
    conn = connect(path)
    try:
        rows = conn.execute(
            """SELECT day, COUNT(*) n, COUNT(DISTINCT source_id) srcs,
                      SUM(hot) total_hot, MAX(hot) max_hot
               FROM item GROUP BY day ORDER BY day DESC LIMIT ?""",
            (days,),
        ).fetchall()
        total = conn.execute("SELECT COUNT(*) c FROM item").fetchone()["c"]
        runs = conn.execute("SELECT COUNT(*) c FROM run").fetchone()["c"]
        span = conn.execute(
            "SELECT MIN(day) a, MAX(day) b FROM item").fetchone()
        return {
            "total_items": total,
            "total_runs": runs,
            "from": span["a"], "to": span["b"],
            "days": [dict(r) for r in rows],
        }
    finally:
        conn.close()


def trend(uid=None, url=None, path=None):
    """一个帖子跨天的热度曲线。

    uid 优先；只给 url 也能查（会换算成 uid）。
    """
    if not uid and url:
        uid = "u:" + url.rstrip("/").rsplit("/", 1)[-1]
    if not uid:
        raise ValueError("trend 需要 uid 或 url")
    conn = connect(path)
    try:
        rows = conn.execute(
            """SELECT i.day, i.hot, i.views, i.rank, i.title, s.name AS source
               FROM item i JOIN source s ON s.id = i.source_id
               WHERE i.uid = ? ORDER BY i.day""",
            (uid,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def rising(days=7, limit=15, path=None):
    """近 N 天涨得最猛的帖子：最后一次看到的热度 - 第一次看到的热度。

    这是落库之后才有的能力 —— 之前只有"今天的热帖"，没有"在涨的"。

    踩过的坑：第一版用 MAX(hot) - MIN(hot) 当涨幅，结果
    「50 → 45」这种降的也被算成涨了 5。必须取**按天排序的首尾值**，
    不能用最大最小值 —— 那个分不清方向。
    """
    conn = connect(path)
    try:
        rows = conn.execute(
            """SELECT h.uid, h.title, h.url, h.sid, h.n,
                      h.hot_from, h.hot_to, h.hot_to - h.hot_from AS gain,
                      h.d_from, h.d_to
               FROM (
                   SELECT uid,
                          MIN(title) AS title,
                          MIN(url)   AS url,
                          MIN(source_id) AS sid,
                          COUNT(*)   AS n,
                          MIN(day)   AS d_from,
                          MAX(day)   AS d_to,
                          (SELECT hot FROM item x
                            WHERE x.uid = g.uid ORDER BY x.day  LIMIT 1) AS hot_from,
                          (SELECT hot FROM item x
                            WHERE x.uid = g.uid ORDER BY x.day DESC LIMIT 1) AS hot_to
                   FROM item g
                   GROUP BY uid
               ) h
               WHERE h.n >= 2 AND (h.hot_to - h.hot_from) > 0
               ORDER BY gain DESC LIMIT ?""",
            (limit,),
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            src = conn.execute("SELECT name FROM source WHERE id=?", (d["sid"],)).fetchone()
            d["source"] = src["name"] if src else ""
            out.append(d)
        return out
    finally:
        conn.close()


def search(keyword, limit=20, path=None):
    """标题里找关键词。数据量小，LIKE 够了，不用上 FTS。"""
    conn = connect(path)
    try:
        rows = conn.execute(
            """SELECT i.day, i.title, i.url, i.hot, i.views, s.name AS source
               FROM item i JOIN source s ON s.id = i.source_id
               WHERE i.title LIKE ?
               ORDER BY i.day DESC, i.hot DESC LIMIT ?""",
            (f"%{keyword}%", limit),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


# ---------------------------------------------------------------- CLI

def _main():
    import argparse

    ap = argparse.ArgumentParser(description="贴吧日报数据层")
    ap.add_argument("--db", default=None, help="数据库路径")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="建表（幂等）")
    p = sub.add_parser("stats", help="每天多少条")
    p.add_argument("--days", type=int, default=30)

    p = sub.add_parser("trend", help="一个帖子的热度曲线")
    p.add_argument("--uid")
    p.add_argument("--url")

    p = sub.add_parser("rising", help="近 N 天涨得最猛的")
    p.add_argument("--days", type=int, default=7)
    p.add_argument("--limit", type=int, default=15)

    p = sub.add_parser("search", help="标题里搜关键词")
    p.add_argument("keyword")
    p.add_argument("--limit", type=int, default=20)

    p = sub.add_parser("sql", help="直接跑 SELECT（临时分析用）")
    p.add_argument("query")

    a = ap.parse_args()
    db = a.db

    if a.cmd == "init":
        print("已建表:", init(db))

    elif a.cmd == "stats":
        s = stats(db, a.days)
        print(f"库：{db or DB_PATH}")
        print(f"跨度：{s['from']} ~ {s['to']}")
        print(f"总条数 {s['total_items']}，跑过 {s['total_runs']} 轮\n")
        print(f"{'日期':<12}{'条数':>6}{'源':>4}{'总热度':>9}{'最高':>8}")
        for d in s["days"]:
            print(f"{d['day']:<12}{d['n']:>6}{d['srcs']:>4}"
                  f"{d['total_hot'] or 0:>9}{d['max_hot'] or 0:>8}")

    elif a.cmd == "trend":
        rows = trend(a.uid, a.url, db)
        if not rows:
            print("没找到。检查 uid/url 对不对。")
            return
        print(f"{rows[0]['title']}\n{rows[0]['source']}\n")
        print(f"{'日期':<12}{'热度':>8}{'浏览':>9}{'排名':>5}")
        for r in rows:
            print(f"{r['day']:<12}{r['hot']:>8}{r['views']:>9}{r['rank']:>5}")

    elif a.cmd == "rising":
        rows = rising(a.days, a.limit, db)
        if not rows:
            print("没有涨的（可能只有一天数据）。")
            return
        print(f"{'涨幅':>6}  {'热度':>12}  标题")
        for r in rows:
            print(f"{r['gain']:>6}  {r['hot_from']:>5} → {r['hot_to']:<5}  "
                  f"[{r['source']}] {r['title'][:38]}")

    elif a.cmd == "search":
        rows = search(a.keyword, a.limit, db)
        if not rows:
            print("没找到。")
            return
        for r in rows:
            print(f"{r['day']}  {r['hot']:>6}  [{r['source']}] {r['title'][:40]}")

    elif a.cmd == "sql":
        conn = connect(db)
        try:
            rows = conn.execute(a.query).fetchall()
            if not rows:
                print("（空）")
                return
            cols = rows[0].keys()
            print("  ".join(cols))
            print("-" * 60)
            for r in rows[:200]:
                print("  ".join("" if v is None else str(v) for v in r))
        finally:
            conn.close()


if __name__ == "__main__":
    _main()
