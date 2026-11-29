---
name: jobbot-safe-send
description: 在用户明确授权后执行 ai.robot.cv 真实发送。用于 `--send`/`--yes` 外发、发送前预检、发送中监控与发送后对账；未授权时只做只计划。
---

# Jobbot 授权发送

## 授权闸

只有用户当前消息明确要求发送、投递或执行 `--send` 时才继续。仅提到“优化”“实测”“继续”不构成外发授权。未授权时改用 `jobbot-plan`。

## 发送前

1. 现读 `AGENTS.md`、`config/config.yaml` 与 `config/profile.yaml`，确认平台、数量、20–45 秒发送间隔、2–5 秒导航间隔和 7 日去重；档案必须属于当前使用者，先运行 `jobbot --config config/config.yaml sync-profile`。
2. 运行 `doctor`，确认登录态、模型、浏览器和台账可用。
3. 检查无其他 runner；阅读已有计划，核对公司职位去重、薪资/学历/年龄/外语/境外硬闸。
4. 如平台曾被拦截，先确认用户已人工完成验证；不得尝试绕过。

## 执行

- 用户授权后运行 `./start_jobbot.py --send`，记录 run id、runner、桥和看门狗 PID。
- 持续监控主日志、桥日志、扩展发送状态与台账；出现 `requires_action`、验证码或封锁立即停机。
- 不因超时盲目重跑；先核对台账与扩展 records，避免重复发送。

## 发送后

- 核对计划、发送 records、SQLite 台账、审计和日报。
- 逐对计算真实 `sent_at` 间隔，任何一对低于配置下限单独标红。
- 未明确要求时不得提交或推送代码。
