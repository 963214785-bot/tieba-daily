# -*- coding: utf-8 -*-
"""告警出口 —— 所有通知都走这里

支持四种渠道，用环境变量 NOTIFY 选：
  none        不发（默认）
  serverchan  Server酱，推到微信服务号（扫码就能用，最省事）
  webhook     群机器人（企业微信 / 钉钉 / 飞书，格式自动识别）
  email       SMTP 邮件（QQ邮箱 / 163 都行）

关键设计：**发送失败绝不能把主流程搞死**。
告警本身挂了是小问题；因为告警挂掉导致日报也停了，那才是大问题。
所以这里所有异常都吞掉，只返回 False 和一句人话。
"""

import json
import os
import smtplib
import ssl
from email.header import Header
from email.mime.text import MIMEText
from urllib.parse import urlencode
from urllib.request import Request, urlopen

TIMEOUT = 15


# ---------------------------------------------------------------- Server酱

def _send_serverchan(text):
    """Server酱 Turbo 版：POST 表单到 sctapi.ftqq.com/<key>.send

    推送会出现在微信「方糖」服务号里，手机上有提醒。
    """
    key = os.getenv("SERVERCHAN_KEY", "").strip()
    if not key:
        return False, "SERVERCHAN_KEY 是空的"

    # 第一行当标题，剩下的当正文
    lines = [x for x in text.strip().splitlines() if x.strip()]
    title = lines[0][:60] if lines else "贴吧日报告警"
    desp = "\n\n".join(lines[1:]) if len(lines) > 1 else text

    body = urlencode({"title": title, "desp": desp}).encode("utf-8")
    req = Request(
        f"https://sctapi.ftqq.com/{key}.send",
        data=body,
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urlopen(req, timeout=TIMEOUT) as r:
        raw = r.read().decode("utf-8", "replace")

    try:
        data = json.loads(raw)
    except Exception:
        return False, raw[:160]

    # Server酱 成功时 code=0
    if data.get("code") == 0:
        return True, "已推送到微信"
    return False, f"code={data.get('code')} {data.get('message') or data.get('info') or raw[:120]}"


# ---------------------------------------------------------------- 群机器人

def _webhook_payload(url, text):
    """不同厂商的群机器人 JSON 结构不一样，靠 URL 判。"""
    if "feishu.cn" in url:
        return {"msg_type": "text", "content": {"text": text}}
    # 企业微信和钉钉都是 msgtype/text/content 这一套
    return {"msgtype": "text", "text": {"content": text}}


def _send_webhook(url, text):
    body = json.dumps(_webhook_payload(url, text), ensure_ascii=False).encode("utf-8")
    req = Request(url, data=body, method="POST",
                  headers={"Content-Type": "application/json; charset=utf-8"})
    with urlopen(req, timeout=TIMEOUT) as r:
        raw = r.read().decode("utf-8", "replace")
        ok = 200 <= r.status < 300

    # 企业微信/钉钉即使出问题也返回 200，要看 body 里的 errcode
    if ok:
        try:
            data = json.loads(raw)
            if data.get("errcode") not in (None, 0):
                return False, f"接口报错 errcode={data.get('errcode')} {data.get('errmsg', '')}"
            if data.get("code") not in (None, 0):
                return False, f"接口报错 code={data.get('code')} {data.get('msg', '')}"
        except Exception:
            pass
    return ok, raw[:160]


# ---------------------------------------------------------------- 邮件

def _send_email(text):
    host = os.getenv("SMTP_HOST", "smtp.qq.com")
    port = int(os.getenv("SMTP_PORT", "465"))
    user = os.getenv("SMTP_USER", "")
    password = os.getenv("SMTP_PASS", "")      # QQ邮箱是「授权码」不是登录密码
    to = os.getenv("SMTP_TO", "") or user

    if not (user and password and to):
        return False, "SMTP_USER / SMTP_PASS / SMTP_TO 没配全"

    msg = MIMEText(text, "plain", "utf-8")
    msg["Subject"] = Header("贴吧日报告警", "utf-8")
    msg["From"] = user
    msg["To"] = to

    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, context=ctx, timeout=TIMEOUT) as s:
            s.login(user, password)
            s.sendmail(user, [to], msg.as_string())
    else:
        with smtplib.SMTP(host, port, timeout=TIMEOUT) as s:
            s.starttls(context=ctx)
            s.login(user, password)
            s.sendmail(user, [to], msg.as_string())
    return True, f"已发到 {to}"


# ---------------------------------------------------------------- 入口

def send(text):
    """发一条告警。返回 (是否成功, 说明)。永远不抛异常。"""
    mode = os.getenv("NOTIFY", "none").strip().lower()

    if mode == "none":
        return False, "NOTIFY=none，没配渠道"

    try:
        if mode == "serverchan":
            return _send_serverchan(text)

        if mode == "webhook":
            url = os.getenv("WEBHOOK_URL", "").strip()
            if not url:
                return False, "WEBHOOK_URL 是空的"
            return _send_webhook(url, text)

        if mode == "email":
            return _send_email(text)

        return False, f"不认识的 NOTIFY={mode}"
    except Exception as e:
        # 吞掉。告警挂了不能连累主流程。
        return False, f"{type(e).__name__}: {str(e)[:160]}"


def enabled():
    return os.getenv("NOTIFY", "none").strip().lower() != "none"
