#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
电费余额监控 + PushPlus 微信推送（单文件版）

安全声明：
- 账号密码仅用于向 TARGET_URL 所在域名发起登录请求，不会发送到任何其他地址，
  不写入日志，不上传。data.json 已加入 .gitignore，请勿提交到仓库。
"""

import json
import os
import re
import sys
import time
from datetime import datetime

import requests

DATA_FILE = "data.json"
PUSHPLUS_URL = "http://www.pushplus.plus/send"


# ---------------- 配置与持久化 ----------------

def load_data():
    if os.path.exists(DATA_FILE):
        with open(DATA_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_data(data):
    with open(DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def has_gui():
    try:
        import tkinter  # noqa
        return True
    except Exception:
        return False


def ask(prompt, secret=False):
    """优先 tkinter 弹窗，无图形界面降级为终端 input。"""
    if has_gui():
        try:
            from tkinter import simpledialog
            return simpledialog.askstring("配置", prompt, show="*" if secret else None)
        except Exception:
            pass
    return input(prompt + ": ")


# ---------------- 首次引导 ----------------

def ensure_config(data):
    changed = False
    if not data.get("target_url"):
        data["target_url"] = ask("请输入目标网址")
        changed = True
    if not data.get("threshold"):
        v = ask("请输入余额告警红线（数字）")
        data["threshold"] = float(v)
        changed = True
    if not data.get("pushplus_token"):
        data["pushplus_token"] = ask("请输入 PushPlus token")
        changed = True
    if changed:
        save_data(data)
    return data


# ---------------- 登录与 Cookie ----------------

def needs_login(resp):
    if resp.status_code in (401, 403):
        return True
    text = resp.text.lower()
    return any(k in text for k in ("请登录", "login", "sign in", "session expired"))


def do_login(data, session):
    """用保存的账号密码尝试登录，返回是否成功。"""
    login_url = data.get("login_url") or data["target_url"]
    user_field = data.get("user_field", "username")
    pwd_field = data.get("pwd_field", "password")
    payload = {user_field: data.get("username", ""), pwd_field: data.get("password", "")}
    try:
        r = session.post(login_url, data=payload, timeout=15)
        if r.status_code == 200 and not needs_login(r):
            return True
    except Exception:
        pass
    return False


def ensure_auth(data, session):
    """检查 cookie 是否有效，失效则尝试自动登录，失败则弹窗让用户手动填。"""
    r = session.get(data["target_url"], timeout=15)
    if not needs_login(r):
        return r

    # 尝试自动登录
    if data.get("username") and data.get("password"):
        if do_login(data, session):
            save_data(data)
            return session.get(data["target_url"], timeout=15)

    # 降级：弹窗让用户填账号密码
    data["username"] = ask("登录账号")
    data["password"] = ask("登录密码", secret=True)
    save_data(data)
    if do_login(data, session):
        save_data(data)
        return session.get(data["target_url"], timeout=15)
    raise RuntimeError("登录失败，请检查账号密码或登录接口配置")


# ---------------- 余额解析 ----------------

def parse_balance(resp, data):
    # 1) JSON 字段路径
    path = data.get("balance_path")
    if path:
        try:
            obj = resp.json()
            for key in path.split("."):
                obj = obj[key]
            return float(obj)
        except Exception:
            pass

    # 2) 正则
    pattern = data.get("balance_regex")
    if pattern:
        m = re.search(pattern, resp.text)
        if m:
            return float(m.group(1))

    # 3) 兜底：尝试 JSON 自动找余额字段
    try:
        obj = resp.json()
        for k in ("balance", "remain", "money", "yue", "电费余额"):
            if k in obj:
                return float(obj[k])
    except Exception:
        pass

    # 4) 解析失败，让用户指定
    v = ask("未能自动解析余额，请输入余额字段路径(如 data.balance)或正则")
    if v.startswith("data.") or "." in v:
        data["balance_path"] = v
    else:
        data["balance_regex"] = v
    save_data(data)
    raise RuntimeError("已保存解析规则，请重新运行")


# ---------------- 推送 ----------------

def push(data, title, content):
    last = data.get("last_push_ts", 0)
    if time.time() - last < 60:
        return
    payload = {
        "token": data["pushplus_token"],
        "title": title,
        "content": content,
        "template": "txt",
    }
    try:
        requests.post(PUSHPLUS_URL, json=payload, timeout=15)
        data["last_push_ts"] = time.time()
        save_data(data)
    except Exception as e:
        print("推送失败:", e)


# ---------------- 主流程 ----------------

def main():
    data = ensure_config(load_data())
    session = requests.Session()
    session.cookies.update(data.get("cookies", {}))

    try:
        resp = ensure_auth(data, session)
        balance = parse_balance(resp, data)
    except Exception as e:
        push(data, "电费监控异常", str(e))
        sys.exit(1)

    threshold = float(data["threshold"])
    alerted = data.get("alerted", False)

    if balance < threshold and not alerted:
        push(data, "电费余额不足",
             f"当前余额 {balance:.2f} 元，低于红线 {threshold:.2f} 元。\n时间：{datetime.now():%Y-%m-%d %H:%M}")
        data["alerted"] = True
    elif balance >= threshold and alerted:
        data["alerted"] = False

    data["last_balance"] = balance
    data["last_check"] = datetime.now().isoformat()
    data["cookies"] = session.cookies.get_dict()
    save_data(data)


if __name__ == "__main__":
    main()