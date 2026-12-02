# v1.2.3 验收记录

2026-12-03，macOS 实际安装版。

- 内置列表为 WorkBuddy App、CodeBuddy CLI、Claude Code、Codex、Antigravity、Cola。独立 Gemini CLI、豆包工作 CLI 不再出现在调用、配置、登录和自动安装列表；旧安装文件不删除，API/自定义 CLI 保留。
- GET /api/engines：WorkBuddy 账号实时返回 17 个模型，默认 auto。
- 直接向生成接口请求 gemini/doubao：均返回 HTTP 400，未启动子进程。
- 独立空目录验证 WorkBuddy 自动连接：unverified → verifying → ready，无手动登录终端、无小说上下文。失败后不自动反复发送测试。
- 实际 8788 /api/generate/stream，WorkBuddy auto：done / OK，partial=false，约 4.4 秒。
- 原生 App 已重载新版，准备页显示 WorkBuddy 自动接入说明；引擎下拉确认移除两个 CLI，当前选中 WorkBuddy App · 已验证，默认模型 auto。
- WorkBuddy App 退出时不显示可调用；需打开 App 并保持运行。当前兼容验证版本 5.11.3；本机 broker 协议可能随厂商升级变化。
- 54 项 Python 回归（含本地 HTTP）、18 项前端回归与版本一致性检查通过。
- 更新前 1,674 个稿件及原有配置 SHA256 零变化；应用文件自动备份。
- Antigravity 保留，但本次真实调用受 Gemini 周额度耗尽阻止，不宣称已测通；其他已有正常引擎未重复消耗额度测试。
