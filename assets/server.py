"""Loki 写手空间的本机 Agent / API 桥接。"""
import importlib
import argparse
import json
import os
import re
import secrets
import selectors
import shlex
from concurrent.futures import ThreadPoolExecutor
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.request
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs
import library

LIBRARY_MTIME = Path(library.__file__).stat().st_mtime


def fresh_library():
    global LIBRARY_MTIME
    try:
        mtime = Path(library.__file__).stat().st_mtime
        if mtime != LIBRARY_MTIME:
            importlib.reload(library)
            LIBRARY_MTIME = mtime
    except OSError:
        pass
    return library

ROOT = Path(__file__).resolve().parent
ENGINE_CONFIG_FILE = ROOT / "_workbench-engines.json"
HOSTS = {"localhost:8788", "127.0.0.1:8788"}
ORIGINS = {"http://" + host for host in HOSTS}
LIMIT = 4 * 1024 * 1024
INLINE_PROMPT_MAX_BYTES = 100_000
AGY_INLINE_PROMPT_MAX_BYTES = INLINE_PROMPT_MAX_BYTES


def _default_agy_idle_secs():
    try:
        val = float(os.environ.get("AGY_POST_OUTPUT_IDLE_SECS", "90"))
        return val if val > 0 else 90.0
    except ValueError:
        return 90.0


AGY_POST_OUTPUT_IDLE_SECS = _default_agy_idle_secs()
FILE_CODE = secrets.token_urlsafe(12)
SLOT = threading.Lock()
ACTIVE_LOCK = threading.Lock()
ACTIVE_GEN = {"proc": None, "resp": None, "cancelled": False}
GEN_LOCAL = threading.local()
CONFIG_LOCK = threading.Lock()


def _std_candidates(name, extra=()):
    home = Path.home()
    return [
        *(Path(p) for p in extra),
        home / ".local/bin" / name,
        home / ".npm-global/bin" / name,
        Path("/opt/homebrew/bin") / name,
        Path("/usr/local/bin") / name,
    ]


BUILTIN_ENGINES = {
    "workbuddy": {
        "label": "WorkBuddy App", "candidates": [], "supportsModel": True, "streamJson": True,
        "installHint": "打开并登录 WorkBuddy App，保持 App 运行；返回工作台后自动连接并验证。",
        "docUrl": "https://www.workbuddy.cn/",
    },
    "codebuddy": {
        "label": "CodeBuddy CLI（独立工具，非 WorkBuddy App）",
        "candidates": _std_candidates("codebuddy", [Path.home() / ".codebuddy/bin/codebuddy"]),
        "supportsModel": True,
        "streamJson": True,
        "installHint": "curl -fsSL https://www.codebuddy.cn/cli/install.sh | bash",
        "docUrl": "https://www.workbuddy.ai/docs/zh/cli/installation",
    },
    "claude": {
        "label": "Claude Code (claude)",
        "candidates": _std_candidates("claude", [Path.home() / ".claude/local/claude"]),
        "supportsModel": True,
        "streamJson": True,
        "installHint": "curl -fsSL https://claude.ai/install.sh | bash",
        "docUrl": "https://code.claude.com/docs/en/cli-reference",
    },
    "codex": {
        "label": "Codex (codex)",
        "candidates": _std_candidates("codex"),
        "supportsModel": True,
        "streamJson": False,
        "installHint": "npm install -g @openai/codex",
        "docUrl": "",
    },
    "agy": {
        "label": "Antigravity (agy)",
        "candidates": _std_candidates("agy"),
        "supportsModel": True,
        "streamJson": True,
        "installHint": "请安装 Antigravity CLI (agy)",
        "docUrl": "",
    },
    "cola": {
        "label": "Cola (cola)",
        "candidates": _std_candidates("cola"),
        "supportsModel": False,
        "streamJson": False,
        "installHint": "请安装 Cola CLI (cola)",
        "docUrl": "",
    },
}
ENGINES = {k: v["candidates"] for k, v in BUILTIN_ENGINES.items()}
MODEL_FLAGS = {k: "--model" for k, v in BUILTIN_ENGINES.items() if v["supportsModel"]}
API_PRESETS = {
    "deepseek": {"name": "DeepSeek", "baseUrl": "", "defaultModel": "", "models": []},
    "doubao": {"name": "豆包 · 火山方舟", "baseUrl": "", "defaultModel": "", "models": []},
    "kimi": {"name": "Kimi", "baseUrl": "", "defaultModel": "", "models": []},
    "zhipu": {"name": "智谱 GLM", "baseUrl": "", "defaultModel": "", "models": []},
    "qwen": {"name": "通义千问", "baseUrl": "", "defaultModel": "", "models": []},
    "siliconflow": {"name": "硅基流动", "baseUrl": "", "defaultModel": "", "models": []},
    "ollama": {"name": "本地 Ollama", "baseUrl": "", "defaultModel": "", "models": []},
    "custom": {"name": "自定义 API", "baseUrl": "", "defaultModel": "", "models": []},
}
CATALOG_LOCK = threading.Lock()
CATALOG_CACHE = (0, [])


def _default_engine_config():
    return {
        "version": 1,
        "initialized": False,
        "builtin": {k: {"enabled": True, "path": ""} for k in BUILTIN_ENGINES},
        "apis": [],
        "customClis": [],
    }


def _mask_secret(value):
    if not value:
        return ""
    if len(value) <= 8:
        return "*" * len(value)
    return f"{value[:4]}...{value[-4:]}"


def _is_local_url(url):
    try:
        host = (urlsplit(url).hostname or "").lower()
        return host in {"localhost", "127.0.0.1", "::1"}
    except ValueError:
        return False


def _clean_models_list(raw):
    if isinstance(raw, str):
        items = [x.strip() for x in re.split(r"[,\n]+", raw) if x.strip()]
    elif isinstance(raw, list):
        items = []
        for item in raw:
            if isinstance(item, str) and item.strip():
                items.append(item.strip())
            elif isinstance(item, dict) and str(item.get("id", "")).strip():
                items.append(str(item["id"]).strip())
    else:
        items = []
    return list(dict.fromkeys(items))[:80]


def load_engine_config():
    with CONFIG_LOCK:
        cfg = _default_engine_config()
        if ENGINE_CONFIG_FILE.is_file():
            try:
                raw = json.loads(ENGINE_CONFIG_FILE.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    cfg["initialized"] = bool(raw.get("initialized", True))
                    raw_builtin = raw.get("builtin") if isinstance(raw.get("builtin"), dict) else {}
                    for name in BUILTIN_ENGINES:
                        entry = raw_builtin.get(name)
                        if isinstance(entry, dict):
                            cfg["builtin"][name] = {
                                "enabled": bool(entry.get("enabled", True)),
                                "path": str(entry.get("path", "") or "").strip(),
                            }
                    if isinstance(raw.get("apis"), list):
                        cfg["apis"] = [a for a in raw["apis"] if isinstance(a, dict) and a.get("id")]
                    if isinstance(raw.get("customClis"), list):
                        cfg["customClis"] = [c for c in raw["customClis"] if isinstance(c, dict) and c.get("id")]
            except (OSError, ValueError):
                pass
        return cfg


def public_engine_config(cfg=None):
    cfg = cfg or load_engine_config()
    apis = []
    for a in cfg.get("apis", []):
        key = str(a.get("apiKey", "") or "")
        apis.append({
            "id": a["id"],
            "name": a.get("name", "API"),
            "enabled": bool(a.get("enabled", True)),
            "baseUrl": a.get("baseUrl", ""),
            "apiKeyMasked": _mask_secret(key),
            "hasApiKey": bool(key),
            "defaultModel": a.get("defaultModel", ""),
            "models": _clean_models_list(a.get("models", [])),
        })
    return {
        "version": 1,
        "initialized": bool(cfg.get("initialized", False)),
        "builtin": cfg.get("builtin", {}),
        "apis": apis,
        "customClis": cfg.get("customClis", []),
    }


def save_engine_config(payload):
    global CATALOG_CACHE
    if not isinstance(payload, dict):
        raise ValueError("配置格式无效")
    existing = load_engine_config()
    old_keys = {a["id"]: str(a.get("apiKey", "") or "") for a in existing.get("apis", []) if isinstance(a, dict) and a.get("id")}
    new_cfg = _default_engine_config()
    new_cfg["initialized"] = True
    raw_builtin = payload.get("builtin") if isinstance(payload.get("builtin"), dict) else {}
    for name in BUILTIN_ENGINES:
        entry = raw_builtin.get(name)
        if isinstance(entry, dict):
            new_cfg["builtin"][name] = {
                "enabled": bool(entry.get("enabled", True)),
                "path": str(entry.get("path", "") or "").strip(),
            }
        else:
            new_cfg["builtin"][name] = existing["builtin"][name]
    apis = []
    seen_ids = set()
    for raw_api in (payload.get("apis") if isinstance(payload.get("apis"), list) else []):
        if not isinstance(raw_api, dict):
            continue
        aid = str(raw_api.get("id") or "").strip() or f"api-{uuid.uuid4().hex[:8]}"
        if not re.fullmatch(r"[A-Za-z0-9_-]{2,64}", aid):
            aid = f"api-{uuid.uuid4().hex[:8]}"
        if aid in seen_ids:
            continue
        seen_ids.add(aid)
        name = str(raw_api.get("name") or "").strip()[:80] or "自定义 API"
        base_url = str(raw_api.get("baseUrl") or "").strip()
        if not base_url or not re.match(r"^https?://", base_url, re.I):
            raise ValueError(f"API「{name}」的 Base URL 必须以 http:// 或 https:// 开头")
        old_key = old_keys.get(aid, "")
        if raw_api.get("clearApiKey"):
            api_key = ""
        else:
            incoming_key = str(raw_api.get("apiKey") or "").strip()
            if not incoming_key or incoming_key == "__KEEP__" or (old_key and incoming_key == _mask_secret(old_key)):
                api_key = old_key
            else:
                api_key = incoming_key
        default_model = str(raw_api.get("defaultModel") or "").strip()
        models = _clean_models_list(raw_api.get("models", []))
        if default_model and default_model not in models:
            models = [default_model] + models
        apis.append({
            "id": aid,
            "name": name,
            "enabled": bool(raw_api.get("enabled", True)),
            "baseUrl": base_url.rstrip("/"),
            "apiKey": api_key,
            "defaultModel": default_model,
            "models": models,
        })
    new_cfg["apis"] = apis
    custom_clis = []
    for raw_cli in (payload.get("customClis") if isinstance(payload.get("customClis"), list) else []):
        if not isinstance(raw_cli, dict):
            continue
        cid = str(raw_cli.get("id") or "").strip() or f"cli-{uuid.uuid4().hex[:8]}"
        if not re.fullmatch(r"[A-Za-z0-9_-]{2,64}", cid):
            cid = f"cli-{uuid.uuid4().hex[:8]}"
        if cid in seen_ids:
            continue
        seen_ids.add(cid)
        name = str(raw_cli.get("name") or "").strip()[:80] or "自定义 CLI"
        command = str(raw_cli.get("command") or "").strip()
        if not command:
            raise ValueError(f"自定义 CLI「{name}」的命令模板不能为空")
        try:
            tokens = shlex.split(command)
        except ValueError as err:
            raise ValueError(f"自定义 CLI「{name}」命令解析失败：{err}")
        if not tokens:
            raise ValueError(f"自定义 CLI「{name}」的命令模板不能为空")
        default_model = str(raw_cli.get("defaultModel") or "").strip()
        models = _clean_models_list(raw_cli.get("models", []))
        custom_clis.append({
            "id": cid,
            "name": name,
            "enabled": bool(raw_cli.get("enabled", True)),
            "command": command,
            "stdinMode": bool(raw_cli.get("stdinMode", False)),
            "defaultModel": default_model,
            "models": models,
        })
    new_cfg["customClis"] = custom_clis
    with CONFIG_LOCK:
        fd, tmp_name = tempfile.mkstemp(prefix=".engines-", dir=str(ROOT))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fp:
                json.dump(new_cfg, fp, ensure_ascii=False, indent=2)
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, ENGINE_CONFIG_FILE)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
    with CATALOG_LOCK:
        CATALOG_CACHE = (0, [])
    return new_cfg


import cli_setup
import workbuddy_bridge


def executable(engine, custom_path="", env=None):
    if engine == "workbuddy":
        app = cli_setup.workbuddy_app()
        return str(app / "Contents/MacOS/Electron") if app else None
    # Finder and terminal PATHs differ; prefer the same known client in both.
    search_path = (env or {}).get("PATH") if env else None
    if custom_path:
        expanded = os.path.expanduser(custom_path)
        hit = shutil.which(expanded, path=search_path)
        if hit:
            return hit
    for candidate in BUILTIN_ENGINES.get(engine, {}).get("candidates", []):
        hit = shutil.which(str(candidate))
        if hit:
            return hit
    managed = cli_setup.managed_binary(engine)
    return shutil.which(str(managed), path=search_path) or shutil.which(engine, path=search_path)


def child_environment():
    """CLI processes inherit the terminal; missing proxies fall back to macOS."""
    env = os.environ.copy()
    env["PATH"] = os.pathsep.join(dict.fromkeys(env.get("PATH", "").split(os.pathsep) +
        [str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"]))
    proxies = {}
    try:
        result = subprocess.run(["/usr/sbin/scutil", "--proxy"], capture_output=True,
                                text=True, timeout=3, check=True)
        settings = dict(re.findall(r"^\s*(\w+)\s*:\s*(.*?)\s*$", result.stdout, re.M))
        for prefix, variable, scheme in (("HTTP", "http_proxy", "http"),
                                         ("HTTPS", "https_proxy", "http"),
                                         ("SOCKS", "all_proxy", "socks5h")):
            host, port = settings.get(prefix + "Proxy"), settings.get(prefix + "Port")
            if settings.get(prefix + "Enable") == "1" and host and port and port.isdigit():
                host = f"[{host}]" if ":" in host and not host.startswith("[") else host
                proxies[variable] = f"{scheme}://{host}:{port}"
    except (OSError, subprocess.SubprocessError):
        pass  # Existing environment still works on non-macOS hosts.
    for key in ("http_proxy", "https_proxy", "all_proxy"):
        value = env.get(key) or env.get(key.upper()) or proxies.get(key)
        if value:
            env[key] = env[key.upper()] = value
    bypass = [part.strip() for key in ("no_proxy", "NO_PROXY")
              for part in env.get(key, "").split(",") if part.strip()]
    env["NO_PROXY"] = env["no_proxy"] = ",".join(dict.fromkeys(bypass + ["localhost", "127.0.0.1", "::1"]))
    return env


def cli_detail(stderr, stdout=""):
    if "This client is no longer supported for Gemini Code Assist for individuals" in (stderr or "") + (stdout or ""):
        return "Google 已停止通过 Gemini CLI 为个人账号提供此服务；无需反复登录。请使用 Antigravity，或为 Gemini CLI 配置受支持的企业/API 认证。"
    text = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", stderr or stdout or "")
    text = re.sub(r"(?i)(Bearer\s+)[^\s\"']+", r"\1[redacted]", text)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    # Codex's actual model error often precedes unrelated MCP shutdown warnings.
    primary = [line for line in lines if re.match(r"(?i)^(?:error:|error\b|✖|×)", line)]
    return "\n".join(primary or lines[-12:])[-4000:]


def cancel_active_generation():
    with ACTIVE_LOCK:
        proc = ACTIVE_GEN["proc"]
        resp = ACTIVE_GEN["resp"]
        ACTIVE_GEN["cancelled"] = True
    stopped = False
    if resp is not None:
        try:
            resp.close()
            stopped = True
        except OSError:
            pass
    if proc is not None:
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1.5)
            stopped = True
        except OSError:
            pass
    return stopped


def run_cli(binary, args, env, *, cwd=None, prompt=None, timeout=20):
    tracked = getattr(GEN_LOCAL, "active", False)
    if tracked:
        with ACTIVE_LOCK:
            if ACTIVE_GEN["cancelled"]:
                raise ValueError("已停止本次生成")
    proc = subprocess.Popen([binary, *args], cwd=cwd, env=env, shell=False,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if tracked:
        with ACTIVE_LOCK:
            if ACTIVE_GEN["cancelled"]:
                proc.terminate()
                proc.wait()
                raise ValueError("已停止本次生成")
            ACTIVE_GEN["proc"] = proc
    try:
        stdout, stderr = proc.communicate(input=prompt, timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise
    finally:
        if tracked:
            with ACTIVE_LOCK:
                if ACTIVE_GEN["proc"] is proc:
                    ACTIVE_GEN["proc"] = None
    if tracked:
        with ACTIVE_LOCK:
            if ACTIVE_GEN["cancelled"]:
                raise ValueError("已停止本次生成")
    if proc.returncode:
        detail = cli_detail(stderr, stdout)
        raise ValueError(f"{Path(binary).name} 退出码 {proc.returncode}：{detail or '无错误输出'}")
    return stdout


class CliRPC:
    """Short-lived JSON-lines stdio client, with one deadline and no shell."""
    def __init__(self, binary, args, env, cwd, timeout=25):
        self.error_file = tempfile.TemporaryFile()
        self.process = subprocess.Popen([binary, *args], cwd=cwd, env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.error_file)
        self.selector = selectors.DefaultSelector()
        self.selector.register(self.process.stdout, selectors.EVENT_READ)
        self.buffer = b""
        self.sequence = 0
        self.deadline = time.monotonic() + timeout

    def send(self, method, params, request_id=None):
        payload = dict(jsonrpc="2.0", method=method, params=params)
        if request_id is not None:
            payload["id"] = request_id
        self.process.stdin.write((json.dumps(payload) + "\n").encode())
        self.process.stdin.flush()

    def call(self, method, params):
        self.sequence += 1
        self.send(method, params, self.sequence)
        while True:
            if b"\n" not in self.buffer:
                remaining = self.deadline - time.monotonic()
                if remaining <= 0 or not self.selector.select(remaining):
                    raise ValueError(f"{method} 查询超时")
                chunk = os.read(self.process.stdout.fileno(), 65536)
                if not chunk:
                    self.error_file.seek(0)
                    raise ValueError(cli_detail(self.error_file.read().decode(errors="replace")) or "CLI 协议连接已关闭")
                self.buffer += chunk
                continue
            line, self.buffer = self.buffer.split(b"\n", 1)
            if not line.strip():
                continue
            response = json.loads(line)
            if response.get("id") != self.sequence or "method" in response:
                continue
            if "error" in response:
                raise ValueError(str(response["error"].get("message", response["error"])))
            return response["result"]

    def close(self):
        self.selector.close()
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process.stdin.close()
        self.process.stdout.close()
        self.error_file.close()


def discover_models(engine, binary, env):
    if engine == "cola":
        choices = json.loads(run_cli(binary, ["model", "list", "--json"], env))
        current = json.loads(run_cli(binary, ["model", "current", "--json"], env))
        return dict(models=[dict(id=m["id"], name=m.get("name", m["id"]))
                            for m in choices if m.get("selectable")],
                    defaultModel=current.get("currentModel") or current.get("modelConfig", {}).get("default", {}).get("model", ""),
                    modelSource="cola model list/current --json")
    with tempfile.TemporaryDirectory(prefix="loki-models-") as work:
        rpc = CliRPC(binary, ["acp"] if engine == "agy" else ["app-server", "--stdio"], env, work)
        try:
            rpc.call("initialize", dict(protocolVersion=1, clientCapabilities={},
                     clientInfo=dict(name="loki-writing", version="1")))
            if engine == "agy":
                result = rpc.call("session/new", dict(cwd=work, mcpServers=[]))["models"]
                return dict(models=[dict(id=m["modelId"], name=m.get("name", m["modelId"]))
                                    for m in result["availableModels"]],
                            defaultModel=result.get("currentModelId", ""), modelSource="agy ACP session/new")
            rpc.send("initialized", {})
            models, cursor = [], None
            while True:
                page = rpc.call("model/list", dict(limit=100, **({"cursor": cursor} if cursor else {})))
                models.extend(page["data"])
                cursor = page.get("nextCursor")
                if not cursor:
                    break
            config = rpc.call("config/read", {"includeLayers": False})["config"]
            default = config.get("model") or next((m["model"] for m in models if m.get("isDefault")), "")
            return dict(models=[dict(id=m["model"], name=m.get("displayName", m["model"]))
                                for m in models if not m.get("hidden")], defaultModel=default,
                        modelSource="codex app-server model/list + config/read")
        finally:
            rpc.close()


class SameOriginRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Never forward API credentials or prompts to another origin."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        def origin(url):
            parsed = urlsplit(url)
            return parsed.scheme.lower(), parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80)
        if origin(req.full_url) != origin(newurl):
            raise urllib.error.HTTPError(req.full_url, code, "拒绝跨域 API 重定向", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _urllib_opener(env, target_url):
    proxies = {}
    if not _is_local_url(target_url):
        if env.get("http_proxy"):
            proxies["http"] = env["http_proxy"]
        if env.get("https_proxy"):
            proxies["https"] = env["https_proxy"]
    handlers = [urllib.request.ProxyHandler(proxies), SameOriginRedirectHandler()]
    try:
        handlers.append(urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    except Exception:
        pass
    return urllib.request.build_opener(*handlers)


def _api_chat_url(base_url):
    base = base_url.rstrip("/")
    return base if base.endswith("/chat/completions") else f"{base}/chat/completions"


def _api_models_url(base_url):
    base = base_url.rstrip("/")
    if base.endswith("/chat/completions"):
        base = base[:-len("/chat/completions")]
    return f"{base}/models"


def discover_api_models(api_spec, env, timeout=8):
    url = _api_models_url(api_spec["baseUrl"])
    headers = {"Accept": "application/json"}
    if api_spec.get("apiKey"):
        headers["Authorization"] = f"Bearer {api_spec['apiKey']}"
    req = urllib.request.Request(url, headers=headers, method="GET")
    opener = _urllib_opener(env, url)
    with opener.open(req, timeout=timeout) as resp:
        body = json.loads(resp.read().decode("utf-8", errors="replace"))
    items = body.get("data") if isinstance(body, dict) else (body if isinstance(body, list) else [])
    models = []
    for m in items:
        if isinstance(m, dict) and m.get("id"):
            models.append(dict(id=str(m["id"]), name=str(m.get("name") or m["id"])))
        elif isinstance(m, str) and m.strip():
            models.append(dict(id=m.strip(), name=m.strip()))
    return models[:80]


def resolve_engine(engine_id, cfg=None):
    cfg = cfg or load_engine_config()
    if engine_id in BUILTIN_ENGINES:
        entry = cfg.get("builtin", {}).get(engine_id, {"enabled": True, "path": ""})
        return "builtin", {**BUILTIN_ENGINES[engine_id], "id": engine_id, **entry}
    for api in cfg.get("apis", []):
        if api.get("id") == engine_id:
            return "api", api
    for cli in cfg.get("customClis", []):
        if cli.get("id") == engine_id:
            return "custom_cli", cli
    return None, None


def engine_catalog(force=False):
    global CATALOG_CACHE
    with CATALOG_LOCK:
        timestamp, cached = CATALOG_CACHE
        if not force and cached and time.monotonic() - timestamp < 60:
            return cached
        env = child_environment()
        cfg = load_engine_config()

        def discover_builtin(name):
            meta = BUILTIN_ENGINES[name]
            entry = cfg["builtin"].get(name, {"enabled": True, "path": ""})
            enabled = bool(entry.get("enabled", True))
            path = executable(name, entry.get("path", ""), env=env)
            installed = bool(path)
            available = bool(enabled and installed)
            reason = "" if available else ("已在配置中停用" if installed and not enabled else "未检测到可执行文件")
            item = dict(
                engine=name,
                label=meta["label"],
                kind="builtin",
                enabled=enabled,
                installed=installed,
                available=available,
                path=path,
                supportsModel=meta["supportsModel"],
                models=[],
                defaultModel="",
                reason=reason,
                installHint=meta["installHint"],
                docUrl=meta.get("docUrl", ""),
                modelError="",
            )
            if name == "workbuddy":
                item["modelSelectionNote"] = "复用 WorkBuddy App 登录；默认使用内置执行器 auto，可从账号实时目录选模。"
            if name == "cola":
                item["modelSelectionNote"] = "当前 Cola CLI 仅支持全局切模；此处使用客户端默认模型。"
            if available and name == "workbuddy":
                try: item.update(workbuddy_bridge.discover_models())
                except (OSError, ValueError, KeyError, TypeError):
                    item["modelError"] = "请打开并登录 WorkBuddy App，保持运行后重新检测。"
                    item["available"] = False
                    item["reason"] = item["modelError"]
            if available and name in {"agy", "codex", "cola"}:
                try:
                    item.update(discover_models(name, path, env))
                except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
                    item["modelError"] = f"模型查询失败：{error}"
            item["setup"] = AUTO_SETUP.snapshot()["items"].get(name, {})
            item["loginRequired"] = bool(re.search(r"authentication required|unauthenticated|not logged|login required", item["modelError"], re.I))
            if name == "workbuddy" and available and not item["modelError"]:
                prepare_workbuddy(path)
            item["readiness"] = engine_readiness(name, path)
            item["loginCommand"] = "打开 WorkBuddy App" if name == "workbuddy" and path else cli_setup.login_command(name, path)
            item["statusLabel"] = ("已验证" if item["readiness"]["state"] == "ready" else "需要登录" if item["loginRequired"] else "待验证" if installed else "安装中" if item["setup"].get("state") == "installing" else "未安装")
            if name == "workbuddy" and installed and item["modelError"]:
                item["statusLabel"] = "请打开 App"
                item["readiness"] = dict(state="unverified", message=item["modelError"])
            return item

        with ThreadPoolExecutor(max_workers=4) as pool:
            engines = list(pool.map(discover_builtin, BUILTIN_ENGINES))


        for api in cfg.get("apis", []):
            enabled = bool(api.get("enabled", True))
            base_url = str(api.get("baseUrl", "") or "")
            has_key = bool(api.get("apiKey")) or _is_local_url(base_url)
            available = bool(enabled and base_url and has_key)
            models = [dict(id=m, name=m) for m in _clean_models_list(api.get("models", []))]
            default_model = str(api.get("defaultModel", "") or "")
            if default_model and not any(m["id"] == default_model for m in models):
                models.insert(0, dict(id=default_model, name=default_model))
            reason = "" if available else ("已在配置中停用" if not enabled else "缺少 API Key 或 Base URL")
            engines.append(dict(
                engine=api["id"],
                label=f"{api.get('name', 'API')} (API)",
                kind="api",
                enabled=enabled,
                installed=bool(base_url and has_key),
                available=available,
                path=base_url,
                supportsModel=True,
                models=models,
                defaultModel=default_model or (models[0]["id"] if models else ""),
                reason=reason,
                installHint="",
                docUrl="",
                modelError="",
            ))

        for cli in cfg.get("customClis", []):
            enabled = bool(cli.get("enabled", True))
            cmd_str = str(cli.get("command", "") or "")
            try:
                tokens = shlex.split(cmd_str)
            except ValueError:
                tokens = []
            binary = shutil.which(os.path.expanduser(tokens[0]), path=env.get("PATH")) if tokens else None
            installed = bool(binary)
            available = bool(enabled and installed)
            models = [dict(id=m, name=m) for m in _clean_models_list(cli.get("models", []))]
            default_model = str(cli.get("defaultModel", "") or "")
            reason = "" if available else ("已在配置中停用" if installed and not enabled else "未检测到命令可执行文件")
            engines.append(dict(
                engine=cli["id"],
                label=f"{cli.get('name', '自定义 CLI')} (CLI)",
                kind="custom_cli",
                enabled=enabled,
                installed=installed,
                available=available,
                path=binary,
                supportsModel="{{model}}" in cmd_str,
                models=models,
                defaultModel=default_model,
                reason=reason,
                installHint="",
                docUrl="",
                modelError="",
            ))

        CATALOG_CACHE = (time.monotonic() if not any(e["modelError"] for e in engines) else 0, engines)
        return engines


def test_engine_config(payload):
    if not isinstance(payload, dict):
        raise ValueError("测试参数无效")
    env = child_environment()
    kind = str(payload.get("kind") or "").strip()
    if kind == "api":
        base_url = str(payload.get("baseUrl") or "").strip()
        if not base_url or not re.match(r"^https?://", base_url, re.I):
            raise ValueError("Base URL 必须以 http:// 或 https:// 开头")
        api_key = str(payload.get("apiKey") or "").strip()
        aid = str(payload.get("id") or "").strip()
        if aid and (not api_key or api_key == "__KEEP__" or "..." in api_key or api_key.startswith("*")):
            existing = load_engine_config()
            for item in existing.get("apis", []):
                if item.get("id") == aid:
                    api_key = str(item.get("apiKey") or "")
                    break
        if not api_key and not _is_local_url(base_url):
            raise ValueError("请填写 API Key")
        spec = {"baseUrl": base_url.rstrip("/"), "apiKey": api_key, "defaultModel": str(payload.get("defaultModel") or "").strip()}
        try:
            models = discover_api_models(spec, env, timeout=12)
            return {"ok": True, "message": f"连接成功，检测到 {len(models)} 个模型", "models": [m["id"] for m in models]}
        except urllib.error.HTTPError as err:
            err_body = err.read().decode("utf-8", errors="replace")[:400]
            if err.code in {401, 403}:
                raise ValueError(f"鉴权失败（HTTP {err.code}）：请检查 API Key")
            if err.code not in {404, 405}:
                raise ValueError(f"接口返回 HTTP {err.code}：{err_body}")
        except Exception:
            pass
        if not spec["defaultModel"]:
            raise ValueError("该接口不支持 /models 自动检测，请先填写默认模型 ID 后再测试")
        chat_url = _api_chat_url(spec["baseUrl"])
        body = json.dumps({"model": spec["defaultModel"], "messages": [{"role": "user", "content": "ping"}], "max_tokens": 4}).encode("utf-8")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(chat_url, data=body, headers=headers, method="POST")
        try:
            with _urllib_opener(env, chat_url).open(req, timeout=15) as resp:
                resp.read(4096)
            return {"ok": True, "message": f"连接成功（模型 {spec['defaultModel']} 可用）", "models": [spec["defaultModel"]]}
        except urllib.error.HTTPError as err:
            err_body = err.read().decode("utf-8", errors="replace")[:400]
            raise ValueError(f"对话接口返回 HTTP {err.code}：{err_body}")
        except Exception as err:
            raise ValueError(f"连接失败：{err}")
    if kind == "builtin":
        name = str(payload.get("engine") or "").strip()
        if name not in BUILTIN_ENGINES:
            raise ValueError("未知内置引擎")
        custom_path = str(payload.get("path") or "").strip()
        hit = executable(name, custom_path, env=env)
        if not hit:
            raise ValueError(f"未检测到 {name} 可执行文件，请先安装或指定路径")
        return {"ok": True, "path": hit, "message": f"已检测到：{hit}"}
    if kind == "custom_cli":
        command = str(payload.get("command") or "").strip()
        tokens = shlex.split(command)
        if not tokens:
            raise ValueError("命令模板不能为空")
        hit = shutil.which(os.path.expanduser(tokens[0]), path=env.get("PATH"))
        if not hit:
            raise ValueError(f"未找到可执行文件：{tokens[0]}")
        return {"ok": True, "path": hit, "message": f"命令可用：{hit}"}
    raise ValueError("不支持的测试类型")


def _build_custom_cli_cmd(spec, prompt, model, env):
    tokens = shlex.split(spec["command"])
    if not tokens:
        raise ValueError("自定义 CLI 命令为空")
    binary = shutil.which(os.path.expanduser(tokens[0]), path=env.get("PATH"))
    if not binary:
        raise ValueError(f"未找到自定义 CLI 可执行文件：{tokens[0]}")
    effective_model = model or spec.get("defaultModel", "")
    has_prompt_placeholder = any("{{prompt}}" in t for t in tokens[1:])
    args = []
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if tok == "{{model}}" and not effective_model:
            if args and args[-1] in {"--model", "-m"}:
                args.pop()
            i += 1
            continue
        replaced = tok.replace("{{prompt}}", prompt).replace("{{model}}", effective_model)
        args.append(replaced)
        i += 1
    stdin_text = prompt if (spec.get("stdinMode") or not has_prompt_placeholder) else ""
    return binary, args, stdin_text


def _build_generate_cmd(engine, binary, prompt, model, env, result_file, streaming=False):
    if engine == "codex":
        args = ["exec", "--skip-git-repo-check", "--sandbox", "read-only", "-o", str(result_file)]
        if model:
            args += ["--model", model]
        args += ["-"]
        return args, prompt
    if engine in {"codebuddy", "workbuddy"}:
        prefix = [str(cli_setup.workbuddy_app() / "Contents/Resources/app.asar/cli/dist/codebuddy-lite-wb.mjs")] if engine == "workbuddy" else []
        args = prefix + ["-p"]
        if engine == "workbuddy": args += ["--setting-sources", "none", "--no-session-persistence"]
        if streaming:
            args += ["--output-format", "stream-json", "--include-partial-messages"]
        if model:
            args += ["--model", model]
        return args, prompt
    if engine == "claude":
        args = ["-p", "--no-session-persistence"]
        if streaming:
            args += ["--output-format", "stream-json", "--verbose", "--include-partial-messages"]
        if model:
            args += ["--model", model]
        return args, prompt
    if engine == "gemini":
        args = ["-p", "请按标准输入中的完整请求回答。", "--skip-trust", "--approval-mode", "plan"]
        if streaming:
            args += ["--output-format", "stream-json"]
        if model:
            args += ["--model", model]
        return args, prompt
    if engine == "doubao":
        prompt_bytes = len(prompt.encode("utf-8"))
        if prompt_bytes > INLINE_PROMPT_MAX_BYTES:
            prompt_file = result_file.parent / "prompt.md"
            prompt_file.write_text(prompt, encoding="utf-8")
            short_prompt = "请完整阅读当前工作目录下的 prompt.md 文件，严格遵循其中的全部设定、风格卡、方法论与指令，直接输出最终正文结果，不要输出读取过程说明。"
            args = ["-C", str(result_file.parent), "-p", short_prompt]
        else:
            args = ["-C", str(result_file.parent), "-p", prompt]
        if model:
            args = ["--model", model, *args]
        return args, ""
    if engine == "agy":
        prompt_bytes = len(prompt.encode("utf-8"))
        if prompt_bytes > AGY_INLINE_PROMPT_MAX_BYTES:
            prompt_file = result_file.parent / "prompt.md"
            prompt_file.write_text(prompt, encoding="utf-8")
            short_prompt = "请完整阅读当前工作目录下的 prompt.md 文件，严格遵循其中的全部设定、风格卡、方法论与指令，直接输出最终正文结果，不要输出读取过程说明。"
            args = ["-p", short_prompt, "--mode", "auto", "--add-dir", str(result_file.parent), "--print-timeout", "0", "--disable-slash-commands"]
        else:
            args = ["-p", prompt, "--print-timeout", "0", "--disable-slash-commands"]
        if model:
            args += ["--model", model]
        return args, ""
    # This installed CLI has no per-message --model. Never change global settings silently.
    if model:
        current = json.loads(run_cli(binary, ["model", "current", "--json"], env))
        if model != current.get("currentModel"):
            raise ValueError("当前 Cola CLI 不支持逐次指定模型；请使用客户端默认模型")
    args = ["message", "--session", "writer-" + uuid.uuid4().hex, "--json", "--", prompt]
    env["COLA_CLI_TIMEOUT_MS"] = "900000"
    return args, ""


class EngineOutputError(ValueError):
    """A CLI diagnostic is never manuscript content, even with exit status zero."""


def validate_generated_text(text):
    clean = re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]", "", str(text or "")).strip()
    if re.search(r"authentication required|please (?:use /login|set an auth method)|not (?:logged|signed) in|login required|unauthenticated|invalid api.?key", clean, re.I):
        raise EngineOutputError("引擎尚未登录或认证失效。请在使用前准备中完成官方登录并验证；原稿未改动。")
    return text


READINESS = {}
READINESS_LOCK = threading.RLock()


def engine_readiness(engine, binary):
    with READINESS_LOCK:
        item = READINESS.get(engine, {})
        if not item and binary:
            saved = AUTO_SETUP.settings().get("verified", {}).get(engine, {})
            try: fingerprint = [binary, os.stat(binary).st_mtime_ns]
            except OSError: fingerprint = None
            if saved.get("fingerprint") == fingerprint and time.time() - saved.get("at", 0) < 7 * 86400:
                item = dict(binary=binary, state="ready", message="已通过登录验证，可以开始写作")
        if item.get("binary") != binary:
            return {"state": "unverified", "message": "CLI 已安装，尚未完成登录验证"}
        return {k: v for k, v in item.items() if k != "binary"}


def prepare_workbuddy(binary):
    """Automatically verify an authenticated App once; never retry failed calls in a loop."""
    if not binary:
        return
    with READINESS_LOCK:
        if engine_readiness("workbuddy", binary)["state"] != "unverified":
            return
        try:
            workbuddy_bridge.discover_models()
        except (OSError, ValueError, KeyError, TypeError):
            return
        READINESS["workbuddy"] = dict(binary=binary, state="verifying", message="已连接 WorkBuddy App，正在自动验证（仅发送 OK，不读取小说）…")
        threading.Thread(target=verify_engine, args=("workbuddy", binary), daemon=True).start()


def invalidate_engine(engine, binary, error):
    with READINESS_LOCK:
        READINESS[engine] = dict(binary=binary, state="failed", message=str(error)[:400])
    with AUTO_SETUP.lock:
        settings = AUTO_SETUP.settings()
        settings.get("verified", {}).pop(engine, None)
        AUTO_SETUP.write_settings(settings)
    global CATALOG_CACHE
    with CATALOG_LOCK: CATALOG_CACHE = (0, [])


def verify_engine(engine, binary):
    try:
        result = stream_generate(engine, binary, "Reply with exactly OK. Do not use tools or access files.", timeout=90, persist_draft=False)
        validate_generated_text(result["text"])
        if result.get("partial") or result["text"].strip().strip('`').strip() != "OK":
            raise ValueError("测试未返回 OK，请检查账号、默认模型或额度后重试")
        state, message = "ready", "已通过真实回复验证，可以开始写作"
    except Exception as error:
        state, message = "failed", str(error)[:400]
    with READINESS_LOCK:
        READINESS[engine] = dict(binary=binary, state=state, message=message)
        with AUTO_SETUP.lock:
            data = AUTO_SETUP.settings()
            saved = data.setdefault("verified", {})
            saved.pop(engine, None)
            if state == "ready":
                saved[engine] = dict(fingerprint=[binary, os.stat(binary).st_mtime_ns], at=time.time())
            AUTO_SETUP.write_settings(data)
    global CATALOG_CACHE
    with CATALOG_LOCK:
        CATALOG_CACHE = (0, [])


def _extract_stream_json_text(obj, accumulated):
    """Extract incremental text delta and optional authoritative result from stream-json events."""
    if not isinstance(obj, dict):
        return "", None
    ev_type = obj.get("type")
    if obj.get("is_error") or ev_type == "error" or (ev_type == "result" and str(obj.get("subtype", "")).startswith("error")):
        raise EngineOutputError("CLI 返回错误：" + cli_detail(str(obj.get("error") or obj.get("result") or obj.get("errors") or "生成失败"), ""))
    if ev_type == "system" and obj.get("subtype") == "keepalive":
        return "", None
    if ev_type == "stream_event" and isinstance(obj.get("event"), dict):
        return _extract_stream_json_text(obj["event"], accumulated)
    if ev_type == "content_block_delta":
        delta = obj.get("delta")
        if isinstance(delta, dict) and isinstance(delta.get("text"), str):
            return delta["text"], None
    if ev_type in {"delta", "text", "text_delta", "agent_message_chunk"}:
        for key in ("text", "delta", "content"):
            if isinstance(obj.get(key), str):
                return obj[key], None
    if ev_type == "message" and obj.get("delta") is True and obj.get("role") == "assistant":
        return obj.get("content", ""), None
    if ev_type in {"assistant", "message"}:
        msg = obj.get("message") if isinstance(obj.get("message"), dict) else obj
        if msg.get("role", "assistant") == "assistant":
            content = msg.get("content")
            full = ""
            if isinstance(content, str):
                full = content
            elif isinstance(content, list):
                full = "".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str))
            if full:
                if full.startswith(accumulated):
                    return full[len(accumulated):], None
                if accumulated.endswith(full):
                    return "", None
                return full, None
    if ev_type == "result":
        res = obj.get("result")
        if isinstance(res, str) and res:
            delta = res[len(accumulated):] if res.startswith(accumulated) else ("" if accumulated else res)
            return delta, res
    if isinstance(obj.get("delta"), str):
        return obj["delta"], None
    return "", None


def generate_api(api_spec, prompt, model="", timeout=600):
    env = child_environment()
    effective_model = model or api_spec.get("defaultModel") or (api_spec.get("models") or [""])[0]
    if not effective_model:
        raise ValueError("请先为该 API 配置默认模型 ID")
    url = _api_chat_url(api_spec["baseUrl"])
    payload = json.dumps({"model": effective_model, "messages": [{"role": "user", "content": prompt}], "stream": False}).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_spec.get("apiKey"):
        headers["Authorization"] = f"Bearer {api_spec['apiKey']}"
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with _urllib_opener(env, url).open(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", errors="replace")[:600]
        raise ValueError(f"API 返回 HTTP {err.code}：{detail}")
    except Exception as err:
        raise ValueError(f"API 请求失败：{err}")
    choices = data.get("choices") or []
    if not choices:
        raise ValueError("API 未返回内容")
    msg = choices[0].get("message") or {}
    return str(msg.get("content") or "").strip()


def stream_generate_api(api_spec, prompt, model="", emit=None, timeout=900):
    emit = emit or (lambda event, payload: None)
    env = child_environment()
    effective_model = model or api_spec.get("defaultModel") or (api_spec.get("models") or [""])[0]
    if not effective_model:
        raise ValueError("请先为该 API 配置默认模型 ID")
    start = time.monotonic()
    draft_path, draft_fp = _open_live_draft(api_spec.get("id", "api"))
    url = _api_chat_url(api_spec["baseUrl"])
    payload = json.dumps({"model": effective_model, "messages": [{"role": "user", "content": prompt}], "stream": True}).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "text/event-stream"}
    if api_spec.get("apiKey"):
        headers["Authorization"] = f"Bearer {api_spec['apiKey']}"
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    tracked = getattr(GEN_LOCAL, "active", False)
    parts = []
    cancelled = False
    resp = None
    try:
        if tracked:
            with ACTIVE_LOCK:
                if ACTIVE_GEN["cancelled"]:
                    raise ValueError("已停止本次生成")
        resp = _urllib_opener(env, url).open(req, timeout=timeout)
        if tracked:
            with ACTIVE_LOCK:
                if ACTIVE_GEN["cancelled"]:
                    resp.close()
                    raise ValueError("已停止本次生成")
                ACTIVE_GEN["resp"] = resp
        for raw_line in resp:
            if tracked:
                with ACTIVE_LOCK:
                    if ACTIVE_GEN["cancelled"]:
                        cancelled = True
                        break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or line.startswith(":"):
                continue
            if not line.startswith("data:"):
                continue
            data_str = line[5:].strip()
            if data_str == "[DONE]":
                break
            try:
                chunk = json.loads(data_str)
            except json.JSONDecodeError:
                continue
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta_obj = choices[0].get("delta") or {}
            text_delta = delta_obj.get("content")
            if isinstance(text_delta, str) and text_delta:
                parts.append(text_delta)
                if draft_fp:
                    try:
                        draft_fp.write(text_delta)
                        draft_fp.flush()
                    except OSError:
                        pass
                emit("delta", {"text": text_delta, "elapsedMs": round((time.monotonic() - start) * 1000)})
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", errors="replace")[:600]
        raise ValueError(f"API 返回 HTTP {err.code}：{detail}")
    except OSError as err:
        if tracked:
            with ACTIVE_LOCK:
                cancelled = bool(ACTIVE_GEN["cancelled"])
        if not cancelled:
            raise ValueError(f"API 流式连接中断：{err}")
    finally:
        if resp is not None:
            try:
                resp.close()
            except OSError:
                pass
        if draft_fp:
            try:
                draft_fp.close()
            except OSError:
                pass
        if tracked:
            with ACTIVE_LOCK:
                if ACTIVE_GEN["resp"] is resp:
                    ACTIVE_GEN["resp"] = None
    final_text = "".join(parts).strip()
    draft_rel = f"_ai-drafts/{draft_path.name}" if draft_path else ""
    if cancelled:
        if final_text:
            return {"text": final_text, "partial": True, "warning": "已手动停止，已保留已生成的内容", "draftFile": draft_rel, "durationMs": round((time.monotonic() - start) * 1000)}
        if draft_path:
            draft_path.unlink(missing_ok=True)
        raise ValueError("已停止本次生成")
    if not final_text:
        if draft_path:
            draft_path.unlink(missing_ok=True)
        raise ValueError("API 未返回正文")
    return {"text": final_text, "partial": False, "warning": "", "draftFile": draft_rel, "durationMs": round((time.monotonic() - start) * 1000)}


def generate(engine, binary, prompt, model="", kind="builtin", spec=None):
    if engine == "workbuddy" and kind == "builtin":
        return stream_generate(engine, binary, prompt, model, kind=kind, spec=spec)["text"]

    if kind == "api":
        return generate_api(spec, prompt, model)
    env = child_environment()
    with tempfile.TemporaryDirectory(prefix="loki-writing-") as work:
        result_file = Path(work) / "reply.md"
        if kind == "custom_cli":
            binary, args, stdin_text = _build_custom_cli_cmd(spec, prompt, model, env)
        else:
            args, stdin_text = _build_generate_cmd(engine, binary, prompt, model, env, result_file)
        output = run_cli(binary, args, env, cwd=work, prompt=stdin_text, timeout=915)
        if engine == "codex":
            if not result_file.exists():
                raise ValueError("Codex 成功退出但未生成回复文件")
            return validate_generated_text(result_file.read_text(encoding="utf-8").strip())
        if engine == "cola":
            reply = json.loads(output)
            if not isinstance(reply, dict) or reply.get("timedOut"):
                raise ValueError("Cola 未完成生成")
            if model and reply.get("model") != model:
                raise ValueError("Cola 实际模型与所选模型不一致，请重新检测客户端默认模型")
            return validate_generated_text(str(reply.get("response") or "").strip())
        return validate_generated_text(output.strip())


MAX_AI_DRAFTS = 30


def _prune_old_drafts(draft_dir, keep=MAX_AI_DRAFTS):
    try:
        files = sorted((p for p in draft_dir.glob("*.md") if p.is_file() and not p.is_symlink()),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[keep:]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def _open_live_draft(engine):
    try:
        draft_dir = ROOT / "_ai-drafts"
        draft_dir.mkdir(parents=True, exist_ok=True)
        _prune_old_drafts(draft_dir, keep=max(0, MAX_AI_DRAFTS - 1))
        stamp = time.strftime("%Y%m%d-%H%M%S")
        draft_path = draft_dir / f"{stamp}-{engine}-{uuid.uuid4().hex[:6]}.md"
        return draft_path, draft_path.open("w", encoding="utf-8")
    except OSError:
        return None, None


def stream_generate(engine, binary, prompt, model="", emit=None, timeout=1800, idle_secs=None, kind="builtin", spec=None, persist_draft=True):
    """Run CLI or API generation with live streaming, live disk persistence, and partial-output preservation."""
    if engine == "workbuddy" and not (spec or {}).get("_workbuddy_runtime"):
        with workbuddy_bridge.runtime(child_environment(), model) as runtime:
            return stream_generate(engine, runtime["binary"], prompt, model, emit=emit, timeout=timeout,
                                   idle_secs=idle_secs, kind=kind, spec={"_workbuddy_runtime": runtime}, persist_draft=persist_draft)

    emit = emit or (lambda event, payload: None)
    if kind == "api":
        return stream_generate_api(spec, prompt, model, emit=emit, timeout=min(timeout, 900))
    effective_idle_secs = AGY_POST_OUTPUT_IDLE_SECS if idle_secs is None else float(idle_secs)
    is_stream_json = kind == "builtin" and bool(BUILTIN_ENGINES.get(engine, {}).get("streamJson"))
    is_plain_stream = kind == "custom_cli" or engine == "doubao"
    env = (spec or {}).get("_workbuddy_runtime", {}).get("env") or child_environment()
    start = time.monotonic()
    draft_path, draft_fp = _open_live_draft(engine) if persist_draft else (None, None)
    with tempfile.TemporaryDirectory(prefix="loki-writing-") as work:
        result_file = Path(work) / "reply.md"
        if kind == "custom_cli":
            binary, args, stdin_text = _build_custom_cli_cmd(spec, prompt, model, env)
        else:
            args, stdin_text = _build_generate_cmd(engine, binary, prompt, model, env, result_file, streaming=True)
        tracked = getattr(GEN_LOCAL, "active", False)
        if tracked:
            with ACTIVE_LOCK:
                if ACTIVE_GEN["cancelled"]:
                    raise ValueError("已停止本次生成")
        proc = subprocess.Popen([binary, *args], cwd=work, env=env, shell=False,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        if tracked:
            with ACTIVE_LOCK:
                if ACTIVE_GEN["cancelled"]:
                    proc.terminate()
                    proc.wait()
                    raise ValueError("已停止本次生成")
                ACTIVE_GEN["proc"] = proc
        try:
            if stdin_text:
                proc.stdin.write(stdin_text.encode("utf-8"))
            proc.stdin.close()
        except OSError:
            pass

        import codecs
        out_dec = codecs.getincrementaldecoder("utf-8")("replace")
        err_dec = codecs.getincrementaldecoder("utf-8")("replace")
        stdout_parts, stderr_parts = [], []
        json_line_buf = ""
        json_text_parts = []
        json_final_result = None
        seen_json = False
        seen_result = False
        selector = selectors.DefaultSelector()
        selector.register(proc.stdout, selectors.EVENT_READ, "out")
        selector.register(proc.stderr, selectors.EVENT_READ, "err")
        deadline = start + timeout
        last_tick = start
        last_output_at = None
        timed_out = False
        idle_finished = False
        total_chars = 0

        def write_draft(text_chunk):
            if draft_fp and text_chunk:
                try:
                    draft_fp.write(text_chunk)
                    draft_fp.flush()
                except OSError:
                    pass

        def handle_stream_json_line(line):
            nonlocal json_final_result, seen_json, seen_result, total_chars, last_output_at
            stripped = line.strip()
            if not stripped:
                return
            if stripped.startswith("{") and stripped.endswith("}"):
                try:
                    obj = json.loads(stripped)
                    if isinstance(obj, dict):
                        seen_json = True
                        if obj.get("type") == "result":
                            seen_result = True
                        accumulated = "".join(json_text_parts)
                        delta, final_res = _extract_stream_json_text(obj, accumulated)
                        if final_res:
                            json_final_result = final_res
                            seen_result = True
                        if delta:
                            validate_generated_text(accumulated + delta)
                            json_text_parts.append(delta)
                            total_chars += len(delta)
                            last_output_at = time.monotonic()
                            write_draft(delta)
                            emit("delta", {"text": delta, "elapsedMs": round((time.monotonic() - start) * 1000)})
                        return
                except json.JSONDecodeError:
                    pass
            if not seen_json:
                validate_generated_text("".join(json_text_parts) + line)
                json_text_parts.append(line)
                total_chars += len(line)
                last_output_at = time.monotonic()
                write_draft(line)
                emit("delta", {"text": line, "elapsedMs": round((time.monotonic() - start) * 1000)})

        try:
            while selector.get_map():
                now = time.monotonic()
                remaining = deadline - now
                if remaining <= 0:
                    timed_out = True
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
                    break
                if engine == "agy" and total_chars > 0 and last_output_at is not None and (now - last_output_at) >= effective_idle_secs:
                    idle_finished = True
                    proc.terminate()
                    try:
                        proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=2)
                    break
                events = selector.select(min(1.5, remaining))
                if not events:
                    now = time.monotonic()
                    if engine == "agy" and total_chars > 0 and last_output_at is not None and (now - last_output_at) >= effective_idle_secs:
                        idle_finished = True
                        proc.terminate()
                        try:
                            proc.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            proc.wait(timeout=2)
                        break
                    if now - last_tick >= 1.5:
                        last_tick = now
                        emit("status", {"elapsedMs": round((now - start) * 1000), "chars": total_chars})
                    continue
                for key, _ in events:
                    raw = os.read(key.fd, 4096)
                    if not raw:
                        selector.unregister(key.fileobj)
                        continue
                    if key.data == "out":
                        chunk = out_dec.decode(raw, False)
                        if chunk:
                            stdout_parts.append(chunk)
                            last_output_at = time.monotonic()
                            if is_stream_json:
                                json_line_buf += chunk
                                while "\n" in json_line_buf:
                                    line, json_line_buf = json_line_buf.split("\n", 1)
                                    handle_stream_json_line(line + "\n")
                            else:
                                total_chars += len(chunk)
                                write_draft(chunk)
                                if is_plain_stream:
                                    emit("delta", {"text": chunk, "elapsedMs": round((time.monotonic() - start) * 1000)})
                    else:
                        chunk = err_dec.decode(raw, False)
                        if chunk:
                            stderr_parts.append(chunk)
            tail_out = out_dec.decode(b"", True)
            if tail_out:
                stdout_parts.append(tail_out)
                if is_stream_json:
                    json_line_buf += tail_out
                else:
                    total_chars += len(tail_out)
                    write_draft(tail_out)
                    if is_plain_stream:
                        emit("delta", {"text": tail_out, "elapsedMs": round((time.monotonic() - start) * 1000)})
            if is_stream_json and json_line_buf:
                handle_stream_json_line(json_line_buf)
                json_line_buf = ""
            tail_err = err_dec.decode(b"", True)
            if tail_err:
                stderr_parts.append(tail_err)
            if not timed_out and not idle_finished:
                proc.wait(timeout=5)
        finally:
            if proc.poll() is None:
                proc.terminate()
                try: proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    proc.kill(); proc.wait()
            selector.close()
            proc.stdout.close()
            proc.stderr.close()
            if draft_fp:
                try:
                    draft_fp.close()
                except OSError:
                    pass
            if tracked:
                with ACTIVE_LOCK:
                    if ACTIVE_GEN["proc"] is proc:
                        ACTIVE_GEN["proc"] = None

        stdout_text = "".join(stdout_parts).strip()
        json_text = (json_final_result or "".join(json_text_parts)).strip() if is_stream_json else ""
        stderr_text = "".join(stderr_parts)
        cancelled = False
        if tracked:
            with ACTIVE_LOCK:
                cancelled = bool(ACTIVE_GEN["cancelled"])

        validate_generated_text(stderr_text)
        validate_generated_text(json_text if is_stream_json else stdout_text)
        partial_reason = ""
        if cancelled:
            partial_reason = "已手动停止，已保留已生成的内容"
        elif timed_out:
            partial_reason = "生成已达超时上限，已保留已生成的内容"
        elif idle_finished:
            if seen_result:
                partial_reason = ""
            else:
                secs_label = int(effective_idle_secs) if float(effective_idle_secs).is_integer() else effective_idle_secs
                partial_reason = f"Antigravity {secs_label} 秒无输出，已提前结束，内容可能不完整"
        elif proc.returncode != 0:
            detail = cli_detail(stderr_text, stdout_text)
            has_partial = is_stream_json and bool(json_text or (not seen_json and stdout_text))
            if has_partial and (proc.returncode == 3 or "partial" in detail.lower() or "timeout" in detail.lower()):
                partial_reason = f"生成超时截断（已保留已生成的内容）：{detail}"
            else:
                raise ValueError(f"{Path(binary).name} 退出码 {proc.returncode}：{detail or '无错误输出'}")

        draft_rel = f"_ai-drafts/{draft_path.name}" if draft_path else ""
        if partial_reason:
            partial_text = ""
            if is_stream_json:
                partial_text = json_text or (stdout_text if not seen_json else "")
            elif engine == "codex" and result_file.exists():
                partial_text = result_file.read_text(encoding="utf-8").strip()
            if not partial_text and not is_stream_json:
                partial_text = stdout_text
            if partial_text:
                if draft_path:
                    try:
                        draft_path.write_text(partial_text, encoding="utf-8")
                    except OSError:
                        pass
                return {"text": partial_text, "partial": True, "warning": partial_reason, "draftFile": draft_rel, "durationMs": round((time.monotonic() - start) * 1000)}
            if draft_path:
                draft_path.unlink(missing_ok=True)
            raise ValueError(partial_reason if not timed_out else "CLI 生成超时且尚未产生正文")

        if engine == "codex":
            if not result_file.exists():
                raise ValueError("Codex 成功退出但未生成回复文件")
            final_text = result_file.read_text(encoding="utf-8").strip()
        elif engine == "cola":
            reply = json.loads(stdout_text)
            if not isinstance(reply, dict) or reply.get("timedOut"):
                raise ValueError("Cola 未完成生成")
            if model and reply.get("model") != model:
                raise ValueError("Cola 实际模型与所选模型不一致，请重新检测客户端默认模型")
            final_text = str(reply.get("response") or "").strip()
        elif is_stream_json:
            final_text = json_text or (stdout_text if not seen_json else "")
        else:
            final_text = stdout_text

        validate_generated_text(final_text)
        if not final_text:
            if draft_path:
                draft_path.unlink(missing_ok=True)
            raise ValueError("CLI 未返回正文")
        if draft_path:
            try:
                draft_path.write_text(final_text, encoding="utf-8")
            except OSError:
                pass
        return {"text": final_text, "partial": False, "warning": "", "draftFile": draft_rel, "durationMs": round((time.monotonic() - start) * 1000)}

class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        origin = self.headers.get("Origin")
        if origin in ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        super().end_headers()

    def reply(self, status, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        if (self.headers.get("Host") not in HOSTS or self.headers.get("Origin") not in ORIGINS | {None}
                or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            self.reply(403, {"ok": False, "error": "仅限本地工作台"})
            return False
        return True

    def do_OPTIONS(self):
        if self.allowed():
            self.send_response(204)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.end_headers()

    def library_api(self, method):
        url = urlsplit(self.path)
        if url.path not in {"/api/books", "/api/workspaces", "/api/file", "/api/history"}:
            return False
        if self.headers.get("Origin") == "null" or self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.reply(403, {"error": "请从本机工作台访问"})
            return True
        try:
            lib = fresh_library()
            args = {k: v[0] for k, v in parse_qs(url.query).items()}
            if method == "GET":
                if url.path == "/api/workspaces":
                    result = lib.config()
                elif url.path == "/api/books":
                    result = lib.scan(lib.workspace(args["workspace"]))
                elif url.path == "/api/history":
                    if "historyPath" in args:
                        result = {"text": lib.document(args["workspace"], args["historyPath"]).read_text(encoding="utf-8")}
                    else:
                        result = lib.list_history(args["workspace"], args["path"])
                else:
                    result = {"text": lib.document(args["workspace"], args["path"]).read_text(encoding="utf-8")}
            else:
                if self.headers.get_content_type() != "application/json":
                    raise ValueError("需要 JSON")
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 16 * 1024 * 1024:
                    raise ValueError("文件过大或为空请求")
                data = json.loads(self.rfile.read(size))
                if url.path == "/api/workspaces":
                    result = lib.change(data)
                elif url.path == "/api/file":
                    result = lib.save(data)
                elif url.path == "/api/history":
                    result = lib.save_history(data["workspace"], data["path"], data.get("text"))
                else:
                    raise ValueError("不支持该操作")
            self.reply(200, result)
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.reply(400, {"ok": False, "error": str(error)})
        return True

    def do_GET(self):
        if not self.allowed():
            return
        url_path = urlsplit(self.path).path
        if url_path == "/api/clients/readiness":
            cfg = load_engine_config(); env = child_environment(); items = []
            setup = AUTO_SETUP.snapshot()
            for name, meta in BUILTIN_ENGINES.items():
                entry = cfg["builtin"].get(name, {})
                binary = executable(name, entry.get("path", ""), env=env)
                if name == "workbuddy" and entry.get("enabled", True):
                    prepare_workbuddy(binary)
                status = engine_readiness(name, binary)
                if name == "workbuddy" and binary and status["state"] == "unverified":
                    status = dict(state="unverified", message="请打开并登录 WorkBuddy App；保持运行后将自动连接。")
                if not binary:
                    status = dict(state="missing", message=setup["items"].get(name, {}).get("message", "尚未安装 CLI，可先检测并安装"))
                items.append(dict(engine=name, label=meta["label"], installed=bool(binary), enabled=entry.get("enabled", True), **status))
            return self.reply(200, {"ok": True, "installing": setup["running"], "engines": items})
        if url_path == "/api/clients/setup":
            return self.reply(200, {"ok": True, **AUTO_SETUP.snapshot()})
        if url_path == "/api/health":
            return self.reply(200, {"ok": True, "service": "loki-novel-workbench"})
        if self.library_api("GET"):
            return
        if url_path == "/api/engines":
            force = parse_qs(urlsplit(self.path).query).get("refresh") == ["1"]
            cfg = load_engine_config()
            self.reply(200, {"ok": True, "configInitialized": bool(cfg.get("initialized")), "engines": engine_catalog(force)})
        elif url_path == "/api/engine-config":
            self.reply(200, {"ok": True, "config": public_engine_config(), "presets": API_PRESETS})
        else:
            super().do_GET()

    def send_head(self):
        if self.command == "HEAD" and not self.allowed():
            return
        if urlsplit(self.path).path == "/":
            self.path = "/小说台.html"
        path = Path(self.translate_path(self.path)).resolve()
        if path not in {ROOT / "小说台.html", ROOT / "loki-themes.js"} or not path.is_file():
            self.send_error(404)
            return
        return super().send_head()

    def _read_json_body(self, max_size=LIMIT):
        if self.headers.get_content_type() != "application/json":
            raise ValueError("需要 JSON")
        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= max_size:
            raise ValueError("请求体为空或超出上限")
        data = json.loads(self.rfile.read(size))
        if not isinstance(data, dict):
            raise ValueError("JSON 必须为对象")
        return data

    def parse_generate_request(self):
        if self.headers.get_content_type() != "application/json":
            self.reply(415, {"ok": False, "error": "需要 JSON"})
            return None
        try:
            data = self._read_json_body(LIMIT)
            if self.headers.get("Origin") == "null" and data.get("fileCode") != FILE_CODE:
                self.reply(403, {"ok": False, "error": "本地连接码不正确"})
                return None
            engine, prompt = data["engine"], data["prompt"]
            model = data.get("model", "")
            if not isinstance(model, str) or (model and not re.fullmatch(r"[A-Za-z0-9._:/@+-]+", model)):
                self.reply(400, {"ok": False, "error": "模型 ID 格式无效"})
                return None
            kind, spec = resolve_engine(engine)
            if not kind or not isinstance(prompt, str) or not prompt.strip() or "\0" in prompt:
                raise ValueError
            return engine, prompt, model, kind, spec
        except (ValueError, KeyError, TypeError):
            self.reply(400, {"ok": False, "error": "请检查引擎和提示词，JSON 上限为 4 MiB"})
            return None

    def do_POST(self):
        if not self.allowed():
            return
        if self.library_api("POST"):
            return
        path = urlsplit(self.path).path
        if path == "/api/clients/verify":
            try:
                data = self._read_json_body(1024)
                name = data.get("engine")
                if name not in BUILTIN_ENGINES: raise ValueError("未知客户端")
                cfg = load_engine_config()["builtin"].get(name, {})
                if cfg.get("enabled") is False: raise ValueError("该客户端已停用")
                binary = executable(name, cfg.get("path", ""), env=child_environment())
                if not binary: raise ValueError("请先安装官方 CLI")
                with READINESS_LOCK:
                    if engine_readiness(name, binary)["state"] != "verifying":
                        READINESS[name] = dict(binary=binary, state="verifying", message="正在发送独立的 OK 测试，不读取小说…")
                        threading.Thread(target=verify_engine, args=(name, binary), daemon=True).start()
                global CATALOG_CACHE
                with CATALOG_LOCK: CATALOG_CACHE = (0, [])
                return self.reply(200, {"ok": True, **engine_readiness(name, binary)})
            except (ValueError, OSError) as error:
                return self.reply(400, {"ok": False, "error": str(error)})
        if path == "/api/clients/login":
            try:
                data = self._read_json_body(1024)
                name = data.get("engine")
                if name not in BUILTIN_ENGINES:
                    raise ValueError("未知客户端")
                cfg = load_engine_config()["builtin"].get(name, {})
                if cfg.get("enabled") is False:
                    raise ValueError("请先启用该客户端")
                hit = executable(name, cfg.get("path", ""), env=child_environment())
                if name == "workbuddy":
                    app = cli_setup.workbuddy_app()
                    if not app: raise ValueError("请先安装 WorkBuddy App")
                    subprocess.run(["/usr/bin/open", str(app)], check=True, timeout=10)
                    return self.reply(200, {"ok": True, "message": "已打开 WorkBuddy App；登录后回到工作台验证，无需 CodeBuddy 登录。"})
                return self.reply(200, cli_setup.open_login(name, hit, child_environment()))
            except (ValueError, OSError, subprocess.SubprocessError) as error:
                return self.reply(400, {"ok": False, "error": str(error)})
        if path == "/api/clients/setup":
            try:
                data = self._read_json_body(1024)
                if "enabled" in data:
                    AUTO_SETUP.set_enabled(data["enabled"])
                return self.reply(200, {"ok": True, "started": AUTO_SETUP.start(force=True), **AUTO_SETUP.snapshot()})
            except (ValueError, OSError, TypeError) as error:
                return self.reply(400, {"ok": False, "error": str(error)})
        if path == "/api/engine-config":
            try:
                data = self._read_json_body(1024 * 1024)
                saved = save_engine_config(data)
                return self.reply(200, {"ok": True, "config": public_engine_config(saved), "engines": engine_catalog(True)})
            except (ValueError, OSError, KeyError, TypeError) as error:
                return self.reply(400, {"ok": False, "error": str(error)})
        if path == "/api/engines/test":
            try:
                data = self._read_json_body(256 * 1024)
                result = test_engine_config(data)
                return self.reply(200, result)
            except (ValueError, OSError, KeyError, TypeError) as error:
                return self.reply(400, {"ok": False, "error": str(error)})
        if path == "/api/generate/cancel":
            stopped = cancel_active_generation()
            return self.reply(200, {"ok": True, "cancelled": stopped})
        if path not in {"/api/generate", "/api/generate/stream"}:
            return self.reply(404, {"ok": False, "error": "接口不存在"})
        parsed = self.parse_generate_request()
        if not parsed:
            return
        engine, prompt, model, kind, spec = parsed
        env = child_environment()
        binary = None
        if not spec.get("enabled", True):
            return self.reply(503, {"ok": False, "error": "该引擎已在配置中停用"})
        if kind == "builtin":
            binary = executable(engine, spec.get("path", ""), env=env)
            if not binary:
                return self.reply(503, {"ok": False, "error": "引擎未安装，请在「⚙️ 配置」中查看安装方式或切换其他引擎"})
            if engine_readiness(engine, binary)["state"] != "ready":
                return self.reply(409, {"ok": False, "error": "请先完成使用前准备：官方登录 → 验证连接。原稿未改动。", "code": "engine_not_ready"})
        elif kind == "custom_cli":
            try:
                tokens = shlex.split(spec.get("command", ""))
                binary = shutil.which(os.path.expanduser(tokens[0]), path=env.get("PATH")) if tokens else None
            except ValueError:
                binary = None
            if not binary:
                return self.reply(503, {"ok": False, "error": "未找到自定义 CLI 可执行文件"})
        elif kind == "api":
            if not spec.get("baseUrl") or (not spec.get("apiKey") and not _is_local_url(spec.get("baseUrl", ""))):
                return self.reply(503, {"ok": False, "error": "API 缺少 Base URL 或 API Key"})
        if not SLOT.acquire(blocking=False):
            return self.reply(503, {"ok": False, "error": "当前正在生成，请稍候或先停止"})
        start = time.monotonic()
        with ACTIVE_LOCK:
            ACTIVE_GEN["proc"] = None
            ACTIVE_GEN["resp"] = None
            ACTIVE_GEN["cancelled"] = False
        GEN_LOCAL.active = True
        try:
            if path == "/api/generate/stream":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("Connection", "close")
                self.end_headers()
                def emit(event, payload):
                    frame = f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode("utf-8")
                    try:
                        self.wfile.write(frame)
                        self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError, OSError):
                        cancel_active_generation()
                        raise
                try:
                    result = stream_generate(engine, binary, prompt, model, emit=emit, kind=kind, spec=spec)
                    emit("done", {"ok": True, "engine": engine, **result})
                except (BrokenPipeError, ConnectionResetError):
                    cancel_active_generation()
                except (ValueError, OSError) as error:
                    if kind == "builtin":
                        invalidate_engine(engine, binary, error)
                    print(f"[generate-stream:{engine}] {error}", flush=True)
                    try:
                        emit("error", {"ok": False, "fatal": True, "error": str(error)})
                    except OSError:
                        pass
                return
            text = generate(engine, binary, prompt, model, kind=kind, spec=spec)
            validate_generated_text(text)
            if not text:
                raise ValueError("引擎未返回正文")
            self.reply(200, dict(ok=True, engine=engine, text=text,
                                 durationMs=round((time.monotonic() - start) * 1000)))
        except subprocess.TimeoutExpired:
            self.reply(504, {"ok": False, "error": "生成超时"})
        except (ValueError, OSError) as error:
            if kind == "builtin": invalidate_engine(engine, binary, error)
            print(f"[generate:{engine}] {error}", flush=True)
            self.reply(502, {"ok": False, "error": str(error)})
        finally:
            GEN_LOCAL.active = False
            with ACTIVE_LOCK:
                ACTIVE_GEN["proc"] = None
                ACTIVE_GEN["resp"] = None
                ACTIVE_GEN["cancelled"] = False
            SLOT.release()


AUTO_SETUP = cli_setup.AutoSetup(ROOT, executable, child_environment, load_engine_config)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Loki 小说工作台本机 CLI 桥接")
    parser.add_argument("--port", type=int, default=8788)
    parser.add_argument("--open", action="store_true", help="启动后打开浏览器")
    parser.add_argument("--agy-idle-secs", type=float, default=None, help="Antigravity 输出后空闲超时秒数（默认 90）")
    args = parser.parse_args()
    if not 1 <= args.port <= 65535:
        parser.error("端口范围为 1–65535")
    if args.agy_idle_secs is not None:
        if args.agy_idle_secs <= 0:
            parser.error("--agy-idle-secs 必须大于 0")
        AGY_POST_OUTPUT_IDLE_SECS = args.agy_idle_secs
    HOSTS = {f"localhost:{args.port}", f"127.0.0.1:{args.port}"}
    ORIGINS = {"http://" + host for host in HOSTS}
    os.chdir(ROOT)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError as error:
        parser.exit(1, f"服务启动失败：{error}。可用 --port 指定其他端口。\n")
    def auto_setup_loop():
        while True:
            AUTO_SETUP.start()
            time.sleep(300)
    threading.Thread(target=auto_setup_loop, daemon=True).start()
    url = f"http://127.0.0.1:{args.port}/"
    print("工作台：", url, flush=True)
    if args.open:
        import webbrowser
        threading.Timer(0.2, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
