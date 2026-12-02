# v1.2.2 实测记录

日期：2026-12-03。以下是真实 macOS 安装环境中的观察，不代表所有用户账号或所有模型均可用。

## 引擎真实请求

| 对象 | 实测路径 | 结果 |
|---|---|---|
| WorkBuddy App | App 自带组件、独立空目录、OK 短句 | 返回认证错误；尚未接入，不以独立 CodeBuddy CLI 替代 |
| Claude Code | 工作台 HTTP SSE 生成接口 | done / OK，约 5.5 秒 |
| Codex | 工作台 HTTP SSE 生成接口 | done / OK，约 43.4 秒 |
| Cola | 工作台 HTTP SSE 生成接口 | done / OK，约 4.6 秒 |
| Gemini CLI | 工作台适配器、独立空目录、OK 短句 | 发现并修复目录信任与空 -p 参数；之后仍报认证取消，登录未通过 |
| 豆包工作 CLI | 工作台登录验证接口、OK 短句 | 退出码 4，login_required |
| Antigravity CLI | 工作台登录验证接口、OK 短句 | Authentication required |

CodeBuddy CLI 与 WorkBuddy App 分离，前者默认停用，取消二者的自动安装关联。WorkBuddy App 在实际安装版界面显示“尚未接入”，没有 CodeBuddy 登录按钮。未安装任何额外第三方桥接器，未提取或复制账号凭据。

Gemini 官方登录脚本具备代理和本机回调绕过环境；使用工作台读取的现有系统代理，Google 账号入口与 token 端点分别返回 HTTP 302、404，证明传输可达，不证明 OAuth 成功。未将授权失败归因于账号资格或单纯网络故障。

## 稿件与访问保护

- 更新前后 1,674 个稿件及配置文件的 SHA-256 未变化。
- 重启实际 App 后，Claude、Codex、Cola 的验证状态仍为 ready。
- 实际 HTTP 请求确认 WorkBuddy 不接受生成、CodeBuddy 停用拒绝生成、Gemini/豆包/Antigravity 未验证拒绝生成。
- 48 项后端测试（含本地 HTTP）与 18 项前端测试通过。
- 覆盖：退出码 0 的登录提示、分段登录提示、结构化错误、流式错误、截断连接、取消进程、超时草稿、模型参数、生成期间作者编辑、升级保稿与文件访问边界。
- 本机未配置 OpenAI 兼容 API 或自定义 CLI，所以没有宣称它们通过真实服务商请求；现有离线回归继续执行。

## 仍未完成

WorkBuddy App 的正式接入、Gemini 官方 OAuth 成功及回复、豆包与 Antigravity 登录后回复。不得把“依赖已安装”“目录已信任”“能访问登录端点”记录为上述项验收成功。
