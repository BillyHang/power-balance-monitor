# 电费余额监控 + 微信推送

单文件 Python 程序，定时查询电费余额，低于红线时通过 PushPlus 推送微信，缴费恢复后自动重置，再次低于红线才会再推。

## 解决问题

学生经常忽略电费实时余额，导致欠费停电，为避免必要时的安全问题，特此设计，以提醒学生关注电费余额。

## 前置条件

- Python 3.8+
- PushPlus 实名账号，获取 token：https://www.pushplus.plus

## 安装

```bash
pip install requests
```

## 运行

```bash
python monitor.py
```

## 首次运行说明

首次运行会出现弹窗引导，依次填写目标网址、余额告警红线、PushPlus token；如需登录，会继续弹窗询问账号密码。填写内容保存在本地 data.json，后续运行自动沿用。

注：本程序为本地运行的个人自动化工具，账号密码仅用于向目标网址登录，不会发送到其他地址，不写入日志，不上传。data.json 已加入 .gitignore，请勿提交到仓库。
