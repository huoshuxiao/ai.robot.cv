---
name: jobbot-accept
description: 对 ai.robot.cv 的只计划或授权发送结果做验收与对账。用于核对 run、计划、发送 records、SQLite 台账、审计、日报、随机间隔和退出清理。
---

# Jobbot 验收

## 输入

- 只计划：run id、三平台 `jobbotAutoState`、桥日志、台账。
- 授权发送：额外需要 `jobbotAutoSendState.records`、真实 `sent_at` 和 `/mark_sent` 证据。

## 流程

1. 运行 `python3 .qoder/skills/jobbot-accept/scripts/comment_coverage.py`，要求文件、函数与参数注释缺口为 0。
2. 确认每个平台 `run` 与目标一致，`active=false / phase=done`，`results` 数量达到配置或明确说明候选不足。
2. 只计划验收运行 `python3 data/verify-20261104/run_acceptance.py --since=<起场时间>`；发送验收另运行 `run_limit10_acceptance.py <platform> <run>`。
3. 核对台账 run 行、状态、错误前缀和招呼语全文；发送场景逐对计算间隔，首对也必须检查。
4. 核对 runner/watchdog 退出、桥是否按所有权清理、日报是否刷新。
5. 将“判不了”保留为第三态，不折成通过或失败；看门狗场外停更是正常状态。

## 完成判据

- 验收脚本退出码与红格一致，包装器汇总所有子 EXIT。
- 证据写入 `logs/`，结论引用具体文件与 run id。
- 未授权发送时，台账增量必须为 0。
