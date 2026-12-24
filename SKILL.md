---
name: loki-novel-workbench
version: 1.3.0
description: Build a pure-local, zero-API-key personal novel writing workbench (loki-novel-workbench) inside a user's local folder using bundled templates, an eye-care single-page HTML editor, an init script, and the user's existing AI subscription. Use when the user sends the repository URL, asks to update 小说工作台 / this Skill / an existing workbench, or asks to build a local novel workbench, set up an Obsidian-compatible fiction writing space, organize novel drafts with character sheets and outlines, or create a zero-API writing tool powered by their existing AI agent subscription.
---

# loki-novel-workbench

Build a complete, pure-local, zero-API-key personal novel writing workbench. Instead of giving the user a wall of instructions, this skill ships a real scaffold script (`scripts/init_library.py`), five novel archive templates (`templates/`), a 49-theme eye-care HTML workbench (`assets/novel-workbench.html`), context-packing protocols (`references/`), and an optional local CLI bridge (`assets/cli/`).

## 安装与升级前的许可说明

从 v1.3.0 起，本项目的原创部分采用 PolyForm Noncommercial License 1.0.0（https://polyformproject.org/licenses/noncommercial/1.0.0）。在首次安装或从旧版升级前，向用户说明非商业用途可使用、修改和分享，商用须另行授权。若用户要求沿用旧版 MIT 条款，请保留原版，不要替换为新版。此前按 MIT 发布的版本和 workbuddy_bridge.py 仍按各自原许可使用。此许可不适用于用户自己的稿件。

再分发时附上许可原文或网址，并保留下列署名。安装或打包时带上 LICENSE 与 NOTICE，书架中使用 WORKBENCH-LICENSE.txt 和 WORKBENCH-NOTICE.txt 两个专用文件名。

Required Notice: Copyright (c) 2026 Loki (loki2046-mao). 小说工作台 (loki-novel-workbench) by Loki. https://github.com/loki2046-mao/loki-novel-workbench

## When to Use

- User wants to build a personal novel writing workspace on their computer without configuring paid API keys or cloud databases.
- User wants to organize novel chapters, character sheets, worldbuilding, foreshadowing ledgers, and progress notes into a clean Obsidian-compatible folder.
- User wants a distraction-free local HTML writing UI with split-pane reference view (outline/lore on one side, chapter prose on the other) and one-click context packing.

升级请求直接跳到下方「Agent 升级已有书架」，不要重新初始化。

## Steps

### Step 1: Confirm Target Directory & Preferred Agent(s)

1. Ask the user which local folder should host their novel library (for example, `~/Documents/MyNovels`), unless they already specified a path.
2. Ask which AI agent subscription(s) or API(s) they plan to use (e.g., WorkBuddy App `workbuddy`, standalone CodeBuddy CLI `codebuddy`, Claude Code `claude`, Codex `codex`, Antigravity `agy`, Cola `cola`, an OpenAI-compatible API, or clipboard-only Writing Pack).

### Step 2: Run the Scaffold Script

Run the bundled zero-dependency Python script to initialize (or `--upgrade`) the workspace safely (existing manuscripts are never overwritten):

```bash
python3 scripts/init_library.py "<target_dir>"
```

This creates:

- `00-书架总览.md` (Obsidian-compatible bookshelf index)
- `_模板/` (copied from `templates/`: `00-总纲与世界观.md`, `01-人物状态卡.md`, `02-伏笔与时间线.md`, `03-当前进度.md`, `章节模板.md`)
- `_写作规则与Skill/` (clean folder for the user's own style guides and writing skills)
- `示例作品-雨夜来信/` (generic fictional demo novel so the user can test immediately)
- `小说台.html`, `loki-themes.js`, `server.py`, `library.py`, `启动写作台.command`, `VERSION` (local workbench runtime with pluggable Agent CLI / OpenAI-compatible API / Custom CLI support)

### Step 3: Guide the User Through First Launch & Engine Setup

1. Tell the user to double-click `<target_dir>/启动写作台.command` (or run `python3 <target_dir>/server.py --open`) to launch the local workbench in the browser.
2. Guide them to click **「⚙️ 配置」** in the Writing Assistant panel to enable their installed Agent CLI(s), copy install commands for missing CLIs, or add an OpenAI-compatible API / custom CLI template.
3. Follow `references/writing-pack-protocol.md` whenever the user asks to generate an outline, continue a chapter, polish prose, or sync post-chapter character/foreshadowing updates.
4. Follow `references/agent-workflow-guide.md` for all supported Agent subscription & API modes and safety boundaries.

### Step 4: Verify Before Finishing

- Confirm `<target_dir>/小说台.html`, `<target_dir>/server.py`, and `<target_dir>/示例作品-雨夜来信/` exist.
- Confirm `python3 -m py_compile` and `node --check` pass if you customized `server.py` or inline JavaScript in `小说台.html`.
- Confirm zero API keys and zero private personal data appear anywhere in generated or committed files (`_workbench-engines.json` stays local-only with `0600` permissions).

## Gotchas

- **Never require external API keys or third-party reverse proxies**: Reuse the user's existing subscription safely via desktop Agent file access, clipboard Writing Packs, or official locally installed CLIs.
- **Keep templates clean and fictional**: Never embed real people's names or private author style cards into public templates or demo chapters.
- **Avoid heavy stacks**: Keep the workbench zero-build (plain Markdown + single-file HTML) so manuscripts remain portable and never break on dependency updates.

## Agent 升级已有书架（优先于初始化步骤）

用户发来 https://github.com/loki2046-mao/loki-novel-workbench，或说「更新小说工作台 / 更新这个 Skill / 帮我升级写作台」时，走本流程。只有链接且无法判断安装还是升级时，先定位已有书架。用户已安装的 Skill 即使很旧，也无需先更新它；目标是升级已有书架的应用文件。

1. 使用以前初始化的路径；不知道时，在当前工作目录及附近按文件名找 `小说台.html` / `server.py`，不读取稿件。仍无法唯一定位时，只问一次书架路径，不新建替代书架。
2. 查询 https://github.com/loki2046-mao/loki-novel-workbench/releases/latest 对应的最新稳定 Release（排除 draft / prerelease）。可用 `gh api repos/loki2046-mao/loki-novel-workbench/releases/latest --jq .tag_name`。网络失败应说明原因并停止，不能把旧缓存称为最新。
3. 将官方仓库 clone 到临时目录，再检出该 Release 的准确 tag；或在干净的已有仓库中 fetch 并检出该 tag。不要覆盖仓库未提交修改，不要只 pull 默认分支就当作稳定版。读取该版本的 `SKILL.md`，核对 `VERSION` 与 tag 一致。获取最新应用文件与脚本即可，不要求更新已安装 Skill。
4. 在该稳定版仓库执行一条命令（由 Agent 执行，不交给用户）：

   ```bash
   python3 scripts/update_workbench.py "<已初始化的书架目录>"
   ```

   包装脚本离线运行，复用 `init_library.py --update-app` 的应用备份逻辑，只操作应用文件，不读写小说正文、作者规则或已有模板。旧应用文件（包括自定义页面）备份到 `_workbench-backups/`。若版本相同会成功退出，无需升级；本地更高版本不会被降级。若所检出的旧 Release 尚无包装脚本，Agent 执行 `python3 scripts/init_library.py "<书架目录>" --update-app`。
5. 实际发生升级且对应书架服务在跑时，确认进程属于该书架，按原启动方式、工作目录、端口及参数重启并验证 HTTP 可用；不要泛杀所有 Python 进程，不为静态用户额外启动服务。失败需明确汇报，不能称升级全部完成。
6. 汇报升级前后版本、备份目录及服务状态，明确正文、作者规则和已有模板没有被覆盖。已是最新则告诉用户并结束。

不要让用户自己敲 `git pull` 或 `--update-app`，不要把 Watch 当作必做步骤。写作台「检查更新」仍是手动操作，默认不自动联网，仅读取 GitHub 公开版本信息，不发送用户数据或遥测。

版本以根目录 `VERSION` 为唯一来源；维护者运行 `python3 scripts/sync_version.py` 同步本文件与 HTML。

## v1.2.0 automatic CLI setup

Ship `assets/cli_setup.py` with the runtime. macOS automatic provisioning is opt-in per installation via the UI, limited to recognized desktop clients and official CLI packages. Respect disabled engines; reuse existing executables; do not read/copy credentials. The local `_cli-auto-setup.json` must never be published or overwritten on upgrade. Distinguish installed, login required, and successful real generation. API configuration remains available. Release lookup remains manual; GitHub Release subscriptions are handled by GitHub notification preferences.

## 安装与升级后的首次使用准备（必须交付）

安装应用文件后，打开工作台的「开始写作前，先准备好引擎」引导：检测本机客户端并补齐官方 CLI，逐个打开所需引擎的官方登录，然后点击「验证连接」。用户已授权自动安装时直接执行；未授权时由安装引导的按钮开启。不能把发现可执行文件或 `--version` 成功当作已登录。密码、验证码、Passkey 由用户在官方界面完成，禁止复制凭据。

验证只发送独立的 OK 短句，不发送小说；通过才解锁该引擎。其余引擎可以稍后准备，API 与自定义 CLI 配置入口保留。验证状态最多保留七天，CLI 路径或版本变化需重验，真实生成失败也会撤销验证状态。

CLI 登录提示、结构化错误、流式错误和不完整连接不得作为正文或全文替换候选。实时输出暂存独立草稿；收到有效完成结果后才写回编辑器。中断时保留独立草稿，不能以零丢稿为由覆盖原稿。验收应包含未登录 CodeBuddy CLI 认证失败不改稿与已登录引擎短句成功。

### 接入对象纠正与实测边界

WorkBuddy App 独立接入：检测官方 App，通过本机 broker 委托 App 内置执行器调用，复用 App 登录。用户打开并登录 App、保持运行，返回工作台后自动检测并发送一次 OK 验证；失败不自动循环重试。模型列表实时读取账号目录，默认 auto，可手动选模，不承诺跟随 App 中的手选模型。独立 CodeBuddy CLI 保留，不因 WorkBuddy 检测而安装它。协议随 App 版本可能变化；当前实测 WorkBuddy 5.11.3。

独立 Gemini CLI 和豆包工作 CLI 已从内置调用、配置、登录与自动安装列表移除，旧本机安装和账号文件不删除。OpenAI 兼容 API 和自定义 CLI 保留。Antigravity 仍独立保留，但当前账号 Gemini 周额度为 0，尚未验收生成成功；不能宣称所有引擎可用。
