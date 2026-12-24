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
from urllib.parse import urlparse

import requests

DATA_FILE = "data.json"
PUSHPLUS_URL = "https://www.pushplus.plus/send"


# ---------------- 配置与持久化 ----------------

def load_data():
    if os.path.exists(DATA_FILE):
        try:
            with open(DATA_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
            raise ValueError("data.json 顶层必须是对象")
        except Exception as e:
            backup = DATA_FILE + ".bak"
            try:
                os.replace(DATA_FILE, backup)
            except OSError:
                pass
            print(f"data.json 读取失败（{e}），已备份为 {backup}，重新初始化。", file=sys.stderr)
            return {}
    return {}


def save_data(data):
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DATA_FILE)


def parse_cookie_string(s):
    out = {}
    for part in s.split(";"):
        if "=" in part:
            k, v = part.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def load_cookies(data, session):
    cookies = data.get("cookies") or {}
    if isinstance(cookies, str):
        cookies = parse_cookie_string(cookies)
    if isinstance(cookies, dict):
        session.cookies.update(cookies)


def save_cookies(data, session):
    try:
        data["cookies"] = session.cookies.get_dict()
    except Exception:
        pass


def has_gui():
    try:
        import tkinter  # noqa
        return True
    except Exception:
        return False


def ask(prompt, secret=False):
    """优先 tkinter 弹窗，无图形界面降级为终端 input。取消返回 None。"""
    if has_gui():
        try:
            from tkinter import simpledialog
            return simpledialog.askstring("配置", prompt, show="*" if secret else None)
        except Exception:
            pass
    try:
        return input(prompt + ": ")
    except EOFError:
        return None


def ask_required(prompt, secret=False):
    while True:
        v = ask(prompt, secret=secret)
        if v is None:
            raise RuntimeError("配置已取消")
        v = v.strip()
        if v:
            return v
        print("输入不能为空，请重新输入。")


def is_valid_url(url):
    if not isinstance(url, str):
        return False
    p = urlparse(url.strip())
    return p.scheme in ("http", "https") and bool(p.netloc)


# ---------------- 首次引导 ----------------

def ensure_config(data):
    changed = False
    if not is_valid_url(data.get("target_url")):
        while True:
            url = ask_required("请输入目标网址")
            if not url.startswith(("http://", "https://")):
                url = "http://" + url
            if is_valid_url(url):
                break
            print("网址无效，请重新输入（例如 https://example.com/balance）。")
        data["target_url"] = url
        changed = True
    th = data.get("threshold")
    try:
        if th is None or th == "":
            raise ValueError
        th_val = float(th)
        if th_val != th_val:  # NaN
            raise ValueError
    except (TypeError, ValueError):
        while True:
            v = ask_required("请输入余额告警红线（数字）")
            try:
                th_val = float(v)
                if th_val != th_val:
                    raise ValueError
                break
            except (TypeError, ValueError):
                print("请输入数字，例如 20 或 20.5")
        changed = True
    data["threshold"] = th_val
    if not (data.get("pushplus_token") or "").strip():
        data["pushplus_token"] = ask_required("请输入 PushPlus token")
        changed = True
    if changed:
        save_data(data)
    return data


# ---------------- 登录与 Cookie ----------------

def needs_login(resp):
    if resp.status_code in (401, 403):
        return True
    try:
        obj = resp.json()
    except Exception:
        obj = None
    if isinstance(obj, dict):
        code = obj.get("code", obj.get("status", obj.get("errcode")))
        if code in (401, 403) or str(code) in ("401", "403"):
            return True
        texts = " ".join(str(v) for v in obj.values() if isinstance(v, str))
        low = texts.lower()
        if any(k in texts for k in ("请登录", "未登录", "登录已过期", "请在微信客户端打开链接")):
            return True
        if "session expired" in low or "not logged in" in low:
            return True
        return False
    text = (resp.text or "")
    low = text.lower()
    if any(k in text for k in ("请登录", "未登录", "登录已过期", "请在微信客户端打开链接", "微信客户端")):
        return True
    if "session expired" in low:
        return True
    if re.search(r"\b(log\s*in|sign\s*in)\b", low):
        return True
    return False


def _extract_hidden(html):
    fields = {}
    for m in re.finditer(r"<input\b[^>]*>", html or "", re.I):
        tag = m.group(0)
        if not re.search(r"type\s*=\s*[\"']?hidden", tag, re.I):
            continue
        nm = re.search(r"name\s*=\s*[\"']([^\"']+)[\"']", tag, re.I)
        if not nm:
            continue
        vm = re.search(r"value\s*=\s*[\"']([^\"']*)[\"']", tag, re.I)
        fields[nm.group(1)] = vm.group(1) if vm else ""
    return fields


def do_login(data, session):
    """用保存的账号密码尝试登录，返回是否成功。"""
    login_url = data.get("login_url") or data["target_url"]
    user_field = data.get("user_field", "username")
    pwd_field = data.get("pwd_field", "password")
    payload = {user_field: data.get("username", ""), pwd_field: data.get("password", "")}
    try:
        hidden = {}
        if data.get("login_use_hidden"):
            page = session.get(login_url, timeout=15)
            hidden = _extract_hidden(page.text)
        payload = {**hidden, **payload, **(data.get("login_extra") or {})}
        r = session.post(login_url, data=payload, timeout=15, headers={"Referer": login_url})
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

    # 企业微信/扫码类接口：没有账号密码可填，只能更新 cookies
    if "请在微信客户端打开链接" in (r.text or ""):
        raise RuntimeError("登录态失效：请在企业微信中重新打开电费页面，更新 data.json 里的 cookies")

    # 尝试自动登录
    if data.get("username") and data.get("password"):
        if do_login(data, session):
            save_data(data)
            r = session.get(data["target_url"], timeout=15)
            if not needs_login(r):
                return r

    # 降级：弹窗让用户填账号密码
    data["username"] = ask_required("登录账号")
    data["password"] = ask_required("登录密码", secret=True)
    save_data(data)
    if do_login(data, session):
        save_data(data)
        r = session.get(data["target_url"], timeout=15)
        if not needs_login(r):
            return r
    raise RuntimeError("登录失败，请检查账号密码或登录接口配置（login_url/user_field/pwd_field）")


# ---------------- 余额解析 ----------------

def to_float(v):
    if isinstance(v, bool):
        raise ValueError("bool 不能转余额")
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip().replace(",", "").replace("，", "")
    s = re.sub(r"[¥￥元\s]", "", s)
    if not s:
        raise ValueError("空余额")
    return float(s)


def _json_walk(obj, path):
    for key in path.split("."):
        if isinstance(obj, dict):
            obj = obj[key]
        elif isinstance(obj, list):
            obj = obj[int(key)]
        else:
            raise KeyError(key)
    return obj


def _find_balance(obj, keys, depth=0):
    if depth > 6:
        return None
    if isinstance(obj, dict):
        for k in keys:
            if k in obj and not isinstance(obj[k], (dict, list)):
                try:
                    return to_float(obj[k])
                except (TypeError, ValueError):
                    pass
        for v in obj.values():
            if isinstance(v, (dict, list)):
                r = _find_balance(v, keys, depth + 1)
                if r is not None:
                    return r
    elif isinstance(obj, list):
        for v in obj:
            if isinstance(v, (dict, list)):
                r = _find_balance(v, keys, depth + 1)
                if r is not None:
                    return r
    return None


def _try_rules(resp, data):
    path = data.get("balance_path")
    if path:
        try:
            return to_float(_json_walk(resp.json(), path))
        except Exception:
            pass
    pattern = data.get("balance_regex")
    if pattern:
        try:
            m = re.search(pattern, resp.text)
            if m:
                return to_float(m.group(1) if m.groups() else m.group(0))
        except Exception:
            pass
    return None


def parse_balance(resp, data):
    # 1) 已保存的规则（JSON 路径 / 正则）
    v = _try_rules(resp, data)
    if v is not None:
        return v

    # 2) 兜底：递归找常见余额字段（含厦大接口 room.syje）
    try:
        v = _find_balance(resp.json(), ("balance", "remain", "money", "yue", "电费余额", "syje"))
        if v is not None:
            return v
    except Exception:
        pass

    # 3) 解析失败，让用户指定
    while True:
        v = ask("未能自动解析余额。请输入 JSON 字段路径(如 room.syje)，或正则（如 re:余额：([0-9.]+)）")
        if v is None or not v.strip():
            raise RuntimeError("余额解析失败且未提供规则")
        v = v.strip()
        is_regex = v.startswith("re:") or bool(re.search(r"[()\[\]{}*+?\\|]", v))
        if is_regex:
            pattern = v[3:] if v.startswith("re:") else v
            try:
                re.compile(pattern)
            except re.error as e:
                print("正则语法错误，请重新输入:", e)
                continue
            data["balance_regex"] = pattern
            data.pop("balance_path", None)
        else:
            data["balance_path"] = v
            data.pop("balance_regex", None)
        save_data(data)
        v2 = _try_rules(resp, data)
        if v2 is not None:
            return v2
        print("按该规则仍无法解析余额，请重新输入。")


# ---------------- 推送 ----------------

def push(data, title, content):
    """发送 PushPlus 推送；成功返回 True，失败或限流返回 False。"""
    last = (data.get("last_push") or {}).get(title, 0)
    if time.time() - last < 60:
        print("推送过于频繁，本次跳过:", title)
        return False
    token = (data.get("pushplus_token") or "").strip()
    if not token:
        print("PushPlus token 未配置，跳过推送:", title)
        return False
    payload = {
        "token": token,
        "title": title,
        "content": content,
        "template": "txt",
    }
    try:
        r = requests.post(PUSHPLUS_URL, json=payload, timeout=15)
        try:
            body = r.json()
        except Exception:
            body = None
        if r.status_code != 200 or (isinstance(body, dict) and body.get("code") not in (None, 200, "200")):
            print(f"推送失败: HTTP {r.status_code} {body if body is not None else r.text[:200]}")
            return False
        data.setdefault("last_push", {})[title] = time.time()
        save_data(data)
        return True
    except Exception as e:
        print("推送失败:", e)
        return False


# ---------------- 主流程 ----------------

def main():
    data = ensure_config(load_data())
    session = requests.Session()
    if data.get("user_agent"):
        session.headers.update({"User-Agent": data["user_agent"]})
    load_cookies(data, session)

    try:
        resp = ensure_auth(data, session)
        balance = parse_balance(resp, data)
    except Exception as e:
        save_cookies(data, session)
        push(data, "电费监控异常", str(e))
        sys.exit(1)

    threshold = float(data["threshold"])
    alerted = data.get("alerted", False)

    if balance < threshold and not alerted:
        if push(data, "电费余额不足",
                f"当前余额 {balance:.2f} 元，低于红线 {threshold:.2f} 元。\n时间：{datetime.now():%Y-%m-%d %H:%M}"):
            data["alerted"] = True
    elif balance >= threshold and alerted:
        data["alerted"] = False

    data["last_balance"] = balance
    data["last_check"] = datetime.now().isoformat()
    save_cookies(data, session)
    save_data(data)


if __name__ == "__main__":
    main()
