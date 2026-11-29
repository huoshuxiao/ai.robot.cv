---
name: jobbot-setup
description: 安装、初始化并自检 ai.robot.cv 求职自动化工作区。用于新机器安装、配置简历/Ollama/Chromium、登录平台或排查 doctor 报错。
---

# Jobbot 安装与配置

## 流程

1. 在仓库根目录执行 `pip install -e .`，然后运行 `jobbot --version`。
2. 需要独立工作区时执行 `jobbot init --path <目录>`；进入该目录后编辑 `config/profile.yaml`，只填写真实简历事实。
3. 运行 `jobbot --config config/config.yaml doctor`，核对平台、城市、数量、发送/导航间隔、AI provider、浏览器与台账路径。
4. 本地 AI 需要 Ollama 与配置中的模型可用；需要真实推理时运行 `jobbot --config config/config.yaml doctor --ai-test`。
5. 平台登录执行 `jobbot --config config/config.yaml login --platform <boss|zhaopin|51job>`。出现验证码、滑块或风控时停止，交人工处理，不绕过。

## 完成判据

- `jobbot --version` 返回与 `pyproject.toml` 一致的版本。
- `doctor` 无配置错误，启用平台与 `config/config.yaml` 一致。
- `config/profile.yaml` 不含占位姓名/邮箱，且学历、外语、年龄等劣势与简历一致。
- 不声称登录成功，除非平台登录态检查或真实页面已确认。
