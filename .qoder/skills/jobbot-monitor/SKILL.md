---
name: jobbot-monitor
description: 只读监控 ai.robot.cv 的 runner、桥、看门狗、扩展状态和日志。用于区分平台访问限制、AI 队列等待、扩展卡死与正常硬闸跳过。
---

# Jobbot 监控排障

## 只读流程

1. 运行 `python3 .qoder/skills/jobbot-monitor/scripts/status.py`，读取 runner、watchdog、桥健康度和三平台计划/发送状态。
2. 按 run id 查看 `logs/bridge-start-*.log`、`logs/store-watch-start-*.log` 和主任务输出。
3. 先看 `error / requires_action / phase / updated_at`，再看 `results / records / handled / skipped / filtered`。
4. 区分三类信号：
   - 平台限制：验证码、滑块、访问受限、`requires_action=true` → 停机交人工。
   - AI 队列：桥有 `AI queue`、Ollama 满 CPU、稍后返回有效结果 → 等待，不改平台访问参数。
   - 正常过滤：薪资、学历、外语、城市、排除词硬闸 → 记录原因，不当作故障。

## 进程与日志

- 不终止未知进程；只处理本任务创建且 PID/命令行可确认的 runner、worker、桥或看门狗。
- 主进程退出后，runner/watchdog 应为空；桥若为复用进程可按现场决定保留。
- 看门狗帧停更在无跑场时属于正常，不得判红。

## 输出

给出“结论 / 出处 / 覆盖 / 未查”四行回执，并明确哪个平台、哪个 run、哪条日志支持判断。
