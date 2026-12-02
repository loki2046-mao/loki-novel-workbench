"""Registered local Markdown libraries for Loki Writer Space."""
import json
import os
import re
import tempfile
import threading
import time
import uuid
from pathlib import Path

CONFIG = Path(__file__).with_name("workspaces.json")
LOCK = threading.RLock()
CHAPTER_DIRS = ("正文", "番外", "04-正文")
HISTORY_DIR = "_workbench-history"
MAX_HISTORY_VERSIONS = 20
REPORT = re.compile(r"体检|一致性|施工蓝图|全本|设计包|核查|总报告|报告|证据链")
CORE = re.compile(r"伏笔|时间线|总纲|设定|圣经|大纲|细纲|人物小传|人物状态卡|进度")
SKIP = {"workbench", "loki-themes", "node_modules"}
CN_CHAR = re.compile(r"[\u4e00-\u9fff]")
COUNT = re.compile(r"```[\s\S]*?```|[#>*`_\-\[\]()|\s]+")


def config():
    if not CONFIG.exists():
        root = CONFIG.parent.resolve()
        return {"default": "local", "workspaces": [{"id": "local", "name": root.name, "path": str(root)}]}
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def atomic(path, text):
    mode = (path.stat().st_mode & 0o777) if path.exists() else 0o600
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as out:
        temp = Path(out.name)
        try:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
            os.chmod(temp, mode)
            os.replace(temp, path)
        finally:
            temp.unlink(missing_ok=True)



def change(data):
    with LOCK:
        cfg = config()
        items = cfg["workspaces"]
        if data["action"] == "add":
            path = Path(data["path"]).expanduser()
            if not path.is_absolute() or not path.is_dir():
                raise ValueError("请输入已存在的目录绝对路径")
            path = path.resolve()
            if any(i["path"] == str(path) for i in items):
                raise ValueError("目录已登记")
            item = dict(id=uuid.uuid4().hex, name=path.name, path=str(path))
            items.append(item)
            cfg["default"] = cfg["default"] or item["id"]
        elif data["action"] == "remove":
            items[:] = [i for i in items if i["id"] != data["id"]]
            if cfg["default"] == data["id"]:
                cfg["default"] = items[0]["id"] if items else None
        else:
            raise ValueError("未知操作")
        atomic(CONFIG, json.dumps(cfg, ensure_ascii=False, indent=2) + "\n")
        return cfg


def workspace(key):
    for item in config()["workspaces"]:
        if item["id"] == key:
            path = Path(item["path"])
            if not path.is_absolute() or path.resolve() != path or not path.is_dir():
                raise ValueError("登记目录不可访问")
            return path
    raise ValueError("工作目录未登记")


def document(key, rel):
    root = workspace(key)
    parts = rel.split("/")
    if any(not p or p.startswith(".") or "\\" in p for p in parts) or not rel.lower().endswith(".md"):
        raise ValueError("需要工作目录内的 Markdown 相对路径")
    path = root.joinpath(*parts)
    if path.resolve() != path or (path.exists() and not path.is_file()):
        raise ValueError("文件路径不受支持")
    return path


def _history_location(root, rel):
    parts = [p for p in rel.split("/") if p]
    book_dir = parts[0] if len(parts) > 1 else "_root"
    stem = Path(parts[-1]).stem if parts else "untitled"
    return root / HISTORY_DIR / book_dir, stem, book_dir


def _history_pattern(stem):
    return re.compile(r"^" + re.escape(stem) + r"-\d{8}-\d{6}(?:-\d{3})?\.md$")


def _prune_history(hist_dir, stem, keep=MAX_HISTORY_VERSIONS):
    try:
        pat = _history_pattern(stem)
        files = sorted(
            (p for p in hist_dir.iterdir() if p.is_file() and not p.is_symlink() and pat.fullmatch(p.name)),
            key=lambda p: p.name,
            reverse=True,
        )
        for old in files[keep:]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def save_history(key, rel, text=None):
    with LOCK:
        path = document(key, rel)
        root = workspace(key)
        if rel.startswith(HISTORY_DIR + "/"):
            return {"ok": True, "historyPath": ""}
        if text is None:
            if not path.exists():
                return {"ok": True, "historyPath": ""}
            text = path.read_text(encoding="utf-8-sig", errors="replace")
        elif not isinstance(text, str):
            raise ValueError("需要文本")
        hist_dir, stem, book_dir = _history_location(root, rel)
        hist_dir.mkdir(parents=True, exist_ok=True)
        now = time.time()
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now)) + f"-{int((now % 1) * 1000):03d}"
        hist_name = f"{stem}-{stamp}.md"
        hist_path = hist_dir / hist_name
        atomic(hist_path, text)
        _prune_history(hist_dir, stem, MAX_HISTORY_VERSIONS)
        return {"ok": True, "historyPath": f"{HISTORY_DIR}/{book_dir}/{hist_name}"}


def list_history(key, rel):
    with LOCK:
        document(key, rel)
        root = workspace(key)
        hist_dir, stem, book_dir = _history_location(root, rel)
        if not hist_dir.is_dir():
            return {"items": []}
        pat = _history_pattern(stem)
        items = []
        for p in sorted(
            (x for x in hist_dir.iterdir() if x.is_file() and not x.is_symlink() and pat.fullmatch(x.name)),
            key=lambda x: x.name,
            reverse=True,
        ):
            try:
                mtime = p.stat().st_mtime
            except OSError:
                mtime = 0
            items.append({"historyPath": f"{HISTORY_DIR}/{book_dir}/{p.name}", "name": p.name, "mtime": mtime})
        return {"items": items}


def save(data):
    with LOCK:
        path = document(data["workspace"], data["path"])
        if not isinstance(data["text"], str):
            raise ValueError("需要文本")
        if data.get("createOnly") and path.exists():
            raise ValueError("同名文件已存在")
        current_disk = path.read_text(encoding="utf-8") if path.exists() else None
        if "expectedText" in data:
            if current_disk != data["expectedText"]:
                raise ValueError("文件已被其他窗口修改，请刷新后重试")
        history_path = ""
        if data.get("saveHistory") and current_disk is not None and not data["path"].startswith(HISTORY_DIR + "/"):
            history_path = save_history(data["workspace"], data["path"], current_disk).get("historyPath", "")
        path.parent.mkdir(parents=True, exist_ok=True)
        text = data["text"]
        if data.get("append"):
            if path.exists():
                existing = path.read_text(encoding="utf-8-sig", errors="replace").rstrip()
                text = (existing + "\n\n" + text.lstrip()) if existing else text
            elif data.get("header"):
                text = str(data["header"]).rstrip() + "\n\n" + text.lstrip()
        atomic(path, text)
        return {"ok": True, **({"historyPath": history_path} if history_path else {})}


def extract_book_title(text):
    fm = re.match(r"^---\r?\n([\s\S]*?)\r?\n---(?:\r?\n|$)", text)
    if fm:
        m = re.search(r"^book\s*:\s*(.+?)\s*$", fm.group(1), re.M)
        if m:
            val = m.group(1).strip().strip("\"'").strip()
            if val:
                return val
    m2 = re.search(r"^-\s*\*\*书名\*\*[：:]\s*(.+?)\s*$", text, re.M)
    if m2:
        val = m2.group(1).strip().strip("《》\"'").strip()
        if val:
            return val
    return ""


def scan(root):
    books = []
    def book(folder, loose=False):
        core, chapters, reports, ledger_parts, display_name = [], [], [], [], ""
        def collect(directory, prefix=""):
            nonlocal display_name
            for f in directory.iterdir():
                if f.is_symlink() or not f.is_file() or f.suffix != ".md" or f.name.lower() == "readme.md" or f.name.startswith("."):
                    continue
                text = f.read_text(encoding="utf-8-sig", errors="replace")
                body = re.sub(r"^---\r?\n[\s\S]*?\r?\n---(?:\r?\n|$)", "", text, count=1)
                is_report = (not loose) and (not prefix) and bool(REPORT.search(f.name))
                is_core = (not is_report) and (not prefix) and (f.name.startswith("00-") if loose else bool(CORE.search(f.name)))
                if is_core and (f.name == "02-伏笔与时间线.md" or "伏笔" in text or "待回收" in text or "未回收" in text):
                    ledger_parts.append(f"<!-- file:{f.name} -->\n" + text)
                if not loose and not prefix and not display_name and f.name in {"00-总纲与世界观.md", "00_设定集.md", "00_圣经.md", "00_设定与大纲.md"}:
                    display_name = extract_book_title(text)
                entry = dict(path=prefix+f.name,
                    name=("【番外】" if prefix == "番外/" else "") + f.stem,
                    isChapter=(not is_core and not is_report), isReport=is_report,
                    cnWords=len(CN_CHAR.findall(body)), words=len(COUNT.sub("", body).encode("utf-16-le"))//2)
                if is_report:
                    reports.append(entry)
                elif is_core:
                    core.append(entry)
                else:
                    chapters.append(entry)
        collect(folder)
        dirs = [] if loose else [n for n in CHAPTER_DIRS if not (folder/n).is_symlink() and (folder/n).is_dir()]
        for n in dirs:
            collect(folder/n, n+"/")
        if not loose or core or chapters or reports:
            books.append(dict(name="根目录总览 / 散落文档" if loose else folder.name,
                displayName=("根目录总览 / 散落文档" if loose else (display_name or folder.name)),
                isLooseBucket=loose, chapterDirName="正文" if "正文" in dirs else "04-正文",
                coreFiles=core, chapters=chapters, reportFiles=reports,
                totalWords=sum(c["words"] for c in chapters), ledger="\n\n".join(ledger_parts)))
    def scan_assets(dirname):
        folder = root / dirname
        items = []
        if folder.is_dir() and not folder.is_symlink():
            for f in sorted(folder.iterdir(), key=lambda p: p.name.lower()):
                if f.is_symlink() or not f.is_file() or f.suffix != ".md" or f.name.lower() == "readme.md" or f.name.startswith("."):
                    continue
                items.append(dict(path=f"{dirname}/{f.name}", name=f.stem))
        return items
    book(root, True)
    for folder in sorted(root.iterdir()):
        if not folder.name.startswith((".", "_")) and folder.name not in SKIP and not folder.is_symlink() and folder.is_dir():
            book(folder)
    return {"books": books, "assets": {"styleCards": scan_assets("_style-cards"), "skills": scan_assets("_写作方法论")}}
