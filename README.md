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
