---
name: loki-novel-workbench
description: Build a pure-local, zero-API-key personal novel writing workbench (Loki Novel Workbench) inside a user's local folder using bundled templates, an eye-care single-page HTML editor, an init script, and the user's existing AI subscription. Use when the user asks to build a local novel workbench, set up an Obsidian-compatible fiction writing space, organize novel drafts with character sheets and outlines, or create a zero-API writing tool powered by their existing AI agent subscription.
---

# loki-novel-workbench

Build a complete, pure-local, zero-API-key personal novel writing workbench. Instead of giving the user a wall of instructions, this skill ships a real scaffold script (`scripts/init_library.py`), five novel archive templates (`templates/`), a standalone 6-theme eye-care HTML workbench (`assets/novel-workbench.html`), and context-packing protocols (`references/`).

## When to Use

- User wants to build a personal novel writing workspace on their computer without configuring paid API keys or cloud databases.
- User wants to organize novel chapters, character sheets, worldbuilding, foreshadowing ledgers, and progress notes into a clean Obsidian-compatible folder.
- User wants a distraction-free local HTML writing UI with split-pane reference view (outline/lore on one side, chapter prose on the other) and one-click context packing.

## Steps

### Step 1: Confirm Target Directory & Preferred Agent(s)

1. Ask the user which local folder should host their novel library (for example, `~/Documents/MyNovels`), unless they already specified a path.
2. Ask which AI agent subscription(s) or API(s) they plan to use (e.g., WorkBuddy `codebuddy`, Claude Code `claude`, Gemini CLI `gemini`, 豆包工作 `doubao`, Codex `codex`, Antigravity `agy`, Cola `cola`, an OpenAI-compatible API, or clipboard-only Writing Pack).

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
