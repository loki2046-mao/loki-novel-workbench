# Loki Novel Workbench · 赛博小熊猫的零 API 本地小说写作台

> 一个纯本地、零 API Key、兼容 Obsidian 的个人长篇小说写作台 Skill + 开箱即用脚手架。
>
> 把你攒下来的写小说 Skill、设定集、人物状态卡、伏笔账本和正文全部留在自己电脑本地，直接用你手头已订阅的 AI 会员 / 本地 Agent 完成从细纲、续写到润色的完整闭环。

![Loki Novel Workbench 实拍预览](docs/preview-workbench.png)

## 为什么做这个？

之前我做过一个写长篇小说的网页版工具，但真正想分享给大家用时一直卡在两个现实问题上：

1. **API 配置门槛太高**：网页版强依赖自己接 API，而测下来最适合写中文小说的那几个模型，API 获取和接入对普通人来说太折腾了。
2. **大家手里其实早就有订阅会员**：很多人电脑上本来就在用桌面 Agent 或各种订阅制会员，如果只是想在本地给自己产粮、自娱自乐，完全没必要为了写小说再去额外买按量付费的 API。

所以干脆把这套从 0 到 1 搭本地小说台的过程，连同**脚手架脚本、5 套长篇档案模板、单页护眼写作台 HTML、写作包上下文协议**，全部打包成这个开源项目。

## 里面有什么（不止是一段提示词）

```text
loki-novel-workbench/
├── VERSION                            # 当前版本号（v1.1.0）
├── SKILL.md                           # Agent 技能入口（适配主流本地 Agent）
├── scripts/
│   └── init_library.py                # 零依赖 Python 脚手架：一键初始化或升级书架、模板与本地工作台
├── assets/
│   ├── novel-workbench.html           # 单页本地写作台（护眼主题 + 多模式 + 写作助手 + 引擎配置弹窗）
│   ├── loki-themes.js                 # 内置扩展主题包
│   ├── server.py                      # 零依赖本机桥接服务（多订阅 Agent CLI + OpenAI 兼容 API + 自定义 CLI）
│   ├── library.py                     # 本地书架读写与历史撤销快照模块
│   └── 启动写作台.command              # macOS 双击启动脚本
├── templates/                         # 5 份长篇小说核心 Markdown 模板
│   ├── 00-总纲与世界观.md
│   ├── 01-人物状态卡.md
│   ├── 02-伏笔与时间线.md
│   ├── 03-当前进度.md
│   └── 章节模板.md
├── references/
│   ├── writing-pack-protocol.md       # 「写作包」上下文装配与写后状态回写协议（防止长篇吃书）
│   └── agent-workflow-guide.md        # 多 Agent 订阅额度、OpenAI 兼容 API 与安全红线指南
└── docs/
    └── preview-workbench.png          # 界面预览图
```

## 核心特性

| 模块 | 能力说明 |
| :--- | :--- |
| **纯本地单一数据源** | 全部采用 UTF-8 Markdown 存储，无云端数据库，100% 兼容 Obsidian，换任何工具都不丢稿 |
| **防吃书四件套** | 每本书自带 `总纲与世界观` + `人物状态卡（含 OOC 红线）` + `伏笔与时间线` + `当前进度` |
| **多引擎可插拔接入（v1.1.0）** | 写作助手右上角点「⚙️ 配置」按需勾选本机已订阅的 Agent CLI（**WorkBuddy / Claude Code / Gemini CLI / 豆包工作 / Codex / Antigravity / Cola**），或直接接入任意 **OpenAI 兼容 API**（DeepSeek、豆包火山方舟、Kimi、智谱 GLM、通义千问、硅基流动、本地 Ollama 等）及**自定义 CLI** |
| **护眼单页写作台** | 零构建、零外链依赖，内置多套护眼主题与字号/行距调节，支持工作台 / 双栏对照 / 专注写作 / 沉浸预览与纸面修订审阅 |
| **一键零 API 写作包** | 即使暂不配置本机引擎，也能一键打包设定 + 人物状态 + 伏笔 + 上章结尾 + 写作 Skill，贴入任意外部 Agent 或网页会员 |
| **私有规则隔离与本地撤销** | 自动隐藏 `_写作规则与Skill/` 等下划线目录；AI 写入前自动在本地保留历史快照，随时撤销 |

## 架构一览

```text
┌──────────────────────────────────────────────────────────────────┐
│                  Loki Novel Workbench (v1.1.0)                   │
├─────────────────────────┬────────────────────────────────────────┤
│  本地 Markdown 书架      │         单页写作台 (小说台.html)         │
│  ├── 00-书架总览.md      │  • 多套护眼主题 & 字号/行距微调          │
│  ├── _写作规则与Skill/   │  • 双栏对照 / 专注写作 / 沉浸预览        │
│  ├── _模板/             │  • 纸面修订审阅 & 本地历史撤销快照       │
│  └── 你的小说目录/        │  • 写作助手「⚙️ 配置」弹窗 & 写作包    │
├─────────────────────────┴────────────────────────────────────────┤
│            可插拔创作驱动（订阅额度 / API 自由选择）                │
│  • 本机订阅 Agent CLI：WorkBuddy / Claude / Gemini / 豆包工作 /    │
│    Codex / Antigravity / Cola（支持自定义路径与自定义 CLI 模板）    │
│  • OpenAI 兼容 API：DeepSeek / 火山方舟 / Kimi / 智谱 / Ollama 等  │
│  • 零配置兜底：桌面 Agent 直接读写目录 / 一键复制「写作包」         │
└──────────────────────────────────────────────────────────────────┘
```

## 快速开始

### 方式一：作为 Skill 导入你的 AI Agent（推荐）

将本仓库放到你常用 Agent 的技能目录中，然后直接对你的 Agent 说：

> 用 `loki-novel-workbench` 在 `~/Documents/MyNovels` 帮我搭一个本地小说写作台

### 方式二：一行命令初始化或升级（无需安装任何依赖）

下载或克隆本仓库后，在仓库根目录运行：

```bash
# 全新初始化（自带示例作品《雨夜来信》）
python3 scripts/init_library.py ~/Documents/MyNovels

# 老版本原地升级到 v1.1.0（只更新写作台运行文件，不碰你的小说稿件）
python3 scripts/init_library.py ~/Documents/MyNovels --upgrade
```

执行完后，双击 `~/Documents/MyNovels/启动写作台.command`（或在终端运行 `python3 ~/Documents/MyNovels/server.py --open`），即可在浏览器打开本地工作台；点击写作助手右上角 **「⚙️ 配置」** 选择你要接入的本机 Agent 订阅或 API。

## 隐私与安全承诺

- **订阅优先，API 完全可选**：不强制填写任何付费 API Key，只用本机订阅 Agent 或写作包即可完整使用。
- **零数据上传**：所有设定、大纲、私藏写作 Skill、小说正文及引擎配置（`_workbench-engines.json`，`0600` 权限，前端回显脱敏）100% 留在你的本地硬盘。
- **零私货模板**：仓库内示例作品仅使用通用虚构测试稿，不含任何私人数据。

## License

MIT — 欢迎自由使用、二次改造，注明来源 [Loki](https://github.com/loki2046-mao) 即可。
