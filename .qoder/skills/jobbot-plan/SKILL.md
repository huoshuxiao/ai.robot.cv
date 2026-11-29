---
name: jobbot-plan
description: 安全执行 ai.robot.cv 只计划流程，不发送简历或招呼语。用于新配置后的平台实搜、候选评估、AI 精排与招呼语生成验证。
---

# Jobbot 只计划

## 安全边界

- 只运行不带 `--send` 的 `./start_jobbot.py`，或 `jobbot --config config/config.yaml plan`。
- 不使用 `--yes`，不调用 `apply`，不点击平台发送按钮。
- 遇到验证码、滑块、封锁或 `requires_action=true` 立即停止并报告，不绕过。

## 流程

1. 现读 `AGENTS.md`、`config/config.yaml` 和 `config/profile.yaml`，确认姓名、邮箱、学历、经历属于当前使用者；运行 `jobbot --config config/config.yaml sync-profile` 后再起跑。
2. 记录启用平台、每轮数量、发送/导航间隔，确认无其他 runner 后执行 `./start_jobbot.py`；长任务使用后台进程并记录 run id。
3. 监控主日志、桥日志和看门狗；用 `.qoder/skills/jobbot-monitor/scripts/status.py` 投影三平台状态。
4. 收官后核对每个平台 `active=false / phase=done`、`results` 数量、`error` 与 `requires_action`。
5. 报告实际搜索量、硬闸跳过量、AI 使用量和最终入选；不要把 AI 队列等待写成平台限流。

## 完成判据

- 命令退出码为 0，三平台状态均可读。
- 台账增量保持 0，未产生外发。
- 日志无验证码/封锁信号；如有，明确停机并交人工处理。
