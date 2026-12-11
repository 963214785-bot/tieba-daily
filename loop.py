# -*- coding: utf-8 -*-
"""容器里的定时器 + 看门狗

两个循环同时在跑：

  主循环   每天 RUN_AT 跑一次抓取
  看门狗   每 30 分钟看一眼 health.json，判断"该跑没跑"

为什么要看门狗：主循环要是卡死（sleep 算错、线程挂了），
每天 8 点那次就不会发生 —— 而且没人知道。看门狗专门抓这种情况。

告警策略（防噪音是重点）：
  - 抓取连续失败 ALERT_AFTER(默认2) 次才发告警，不天天吵
  - 发过一次就别一直发，同类问题 ALERT_COOLDOWN(默认6小时) 内不再发
  - 恢复了要发一条"恢复正常"，不然你不知道它好了
"""

import os
import threading
import time
import traceback
from datetime import datetime, timedelta

import daily
import notify

RUN_AT = os.getenv("RUN_AT", "08:00").strip()
# 全新部署可以先跑一次，稳定后改回 0
RUN_ON_START = os.getenv("RUN_ON_START", "0") == "1"

ALERT_AFTER = int(os.getenv("ALERT_AFTER", "2"))          # 连续失败几次才告警
STALE_HOURS = float(os.getenv("STALE_HOURS", "30"))       # 多久没成功算异常
ALERT_COOLDOWN = int(os.getenv("ALERT_COOLDOWN", "6")) * 3600
WATCHDOG_INTERVAL = 1800                                   # 30 分钟看一次

# 记录上次告警时间，防止同一个问题刷屏
_alerted = {}
_lock = threading.Lock()


def alert(kind, text, cooldown=ALERT_COOLDOWN):
    """按类型限流地发告警。"""
    now = time.time()
    with _lock:
        last = _alerted.get(kind, 0)
        if now - last < cooldown:
            remain = (cooldown - (now - last)) / 60
            daily.log(f"  [alert] {kind} 冷却中（还有 {remain:.0f} 分钟），跳过")
            return
        _alerted[kind] = now

    ok, msg = notify.send(text)
    daily.log(f"  [alert] {kind} 发送{'成功' if ok else '失败'}: {msg}")


def seconds_until(hhmm):
    h, m = (int(x) for x in hhmm.split(":"))
    now = datetime.now()
    target = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return (target - now).total_seconds(), target


# ---------------------------------------------------------------- 看门狗

def watchdog():
    daily.log(f"看门狗启动：每 {WATCHDOG_INTERVAL//60} 分钟检查一次，"
              f"超过 {STALE_HOURS:.0f} 小时没成功就告警")

    while True:
        try:
            time.sleep(WATCHDOG_INTERVAL)
            h = daily.load_health()
            age = daily.age_hours(h.get("last_success"))

            if age is None:
                alert("stale", "【贴吧日报】还没有任何成功记录，容器可能一直没跑成功。")
            elif age > STALE_HOURS:
                site = os.getenv("PUBLIC_URL", "").rstrip("/")
                where = f"\n检查：{site}/daily/" if site else ""
                alert("stale",
                      f"【贴吧日报】{age:.0f} 小时没有成功产出了，"
                      f"最后成功 {h.get('last_success')}。\n"
                      f"连续失败 {h.get('consecutive_failures', 0)} 次。"
                      f"{where}")
            else:
                # 健康，把限流清掉，下次真出问题还能立刻告警
                with _lock:
                    _alerted.pop("stale", None)
        except Exception:
            daily.log("看门狗异常：\n" + traceback.format_exc())


# ---------------------------------------------------------------- 主循环

def one_round(reason):
    daily.log(f"--- 触发抓取（{reason}）---")
    before = daily.load_health()
    was_failing = int(before.get("consecutive_failures", 0))

    try:
        health = daily.run_once()
    except Exception:
        # 连 run_once 都炸了（磁盘满、权限问题等），也算一次失败
        daily.log("本轮异常：\n" + traceback.format_exc())
        health = daily.load_health()
        health["ok"] = False
        health["consecutive_failures"] = was_failing + 1
        daily.save_health(health)

    fails = int(health.get("consecutive_failures", 0))

    if not health.get("ok", True):
        bad = [b for b, v in (health.get("bars") or {}).items() if not v.get("ok")]
        if fails >= ALERT_AFTER:
            alert("fail",
                  f"【贴吧日报】连续 {fails} 次抓取失败。\n"
                  f"失败的吧：{'、'.join(bad) or '未知'}\n"
                  f"最后成功：{health.get('last_success') or '无'}\n"
                  f"看日志：ssh brain-ecs 'cd /srv/tieba-daily && docker compose logs --tail 30'")
        else:
            daily.log(f"  失败第 {fails} 次，还没到告警阈值（{ALERT_AFTER}），先记着")
    else:
        if was_failing > 0:
            # 之前坏过，现在好了 —— 这条比"一直正常"更有价值
            alert("recover",
                  f"【贴吧日报】已恢复正常。\n"
                  f"之前连续失败 {was_failing} 次。\n"
                  f"本次成功 {health.get('ok_count')}/{health.get('total_bars')} 个吧。")
        with _lock:
            _alerted.pop("fail", None)

    return health


def main():
    daily.log(f"定时器启动，每天 {RUN_AT} 跑（时区 {time.strftime('%Z')}）")
    if notify.enabled():
        daily.log(f"告警渠道：{os.getenv('NOTIFY')}")
    else:
        daily.log("告警渠道：未配置（NOTIFY=none）—— 出问题不会通知你")

    threading.Thread(target=watchdog, daemon=True).start()

    if RUN_ON_START:
        daily.log("  RUN_ON_START=1，先立刻跑一次")
        one_round("启动首跑")

    while True:
        wait, target = seconds_until(RUN_AT)
        daily.log(f"  下次运行：{target:%Y-%m-%d %H:%M}（还有 {wait/3600:.1f} 小时）")
        time.sleep(wait)
        one_round(f"每天 {RUN_AT}")
        time.sleep(60)     # 防止同一分钟重复触发


if __name__ == "__main__":
    main()
