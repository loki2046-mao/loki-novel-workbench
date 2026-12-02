"""Opt-in local desktop discovery and official CLI provisioning. No credential access."""
import json, os, plistlib, shlex, shutil, subprocess, tempfile, threading, time
from pathlib import Path

SPECS = {
 'claude': ('Claude.app', 'com.anthropic.claudefordesktop', '@anthropic-ai/claude-code'),
 'gemini': ('Gemini.app', 'com.google.GeminiMacOS', '@google/gemini-cli'),
 'doubao': ('DoubaoWork.app', 'com.work.pc.doubao', '@bytedance/doubao-cli'),
 'codex': ('Codex.app', 'com.openai.codex', '@openai/codex'),
 'agy': ('Antigravity.app', 'com.google.antigravity', None),
 'cola': ('Cola.app', 'ai.colaos.desktop', None),
}
LOGIN_ARGS = {'agy':['acp','--login'], 'codex':['login'], 'claude':['auth','login'], 'codebuddy':[], 'gemini':[], 'doubao':['login'], 'cola':['login']}
PREFIX = Path.home()/'.local/share/loki-workbench/clis'

def workbuddy_app():
 for directory in [Path('/Applications'), Path.home()/'Applications']:
  app=directory/'WorkBuddy.app'
  try:
   if plistlib.loads((app/'Contents/Info.plist').read_bytes()).get('CFBundleIdentifier') == 'com.tencent.workbuddy.mac':
    return app
  except (OSError,ValueError,plistlib.InvalidFileException): pass
 return None

def managed_binary(name):
 return PREFIX/name/'bin'/name

def find_app(name):
 filename, bundle, _ = SPECS[name]
 for directory in [Path('/Applications'),Path.home()/'Applications']:
  app=directory/filename
  try:
   if plistlib.loads((app/'Contents/Info.plist').read_bytes()).get('CFBundleIdentifier') == bundle:
    return app
  except (OSError,ValueError,plistlib.InvalidFileException): pass
 return None

class AutoSetup:
 def __init__(self, root, executable, environment, config):
  self.root=root; self.executable=executable; self.environment=environment; self.config=config
  self.lock=threading.RLock(); self.running=False; self.items={}; self.revision=0
  self.file=root/'_cli-auto-setup.json'
 def settings(self):
  try:
   data=json.loads(self.file.read_text())
   return data if isinstance(data,dict) else {}
  except (OSError,ValueError): return {}
 def set_enabled(self, enabled):
  if not isinstance(enabled, bool): raise ValueError("enabled 必须是布尔值")
  with self.lock:
   data=self.settings();data['enabled']=enabled
   self.write_settings(data)
 def write_settings(self,data):
  with tempfile.NamedTemporaryFile(mode='w',dir=self.root,delete=False) as f:
   json.dump(data,f);tmp=Path(f.name)
  try:
   tmp.chmod(0o600);os.replace(tmp,self.file)
  finally:tmp.unlink(missing_ok=True)
 def snapshot(self):
  with self.lock: return {'enabled':self.settings().get('enabled') is True,'running':self.running,'revision':self.revision,'items':dict(self.items)}
 def set_item(self,name,**data):
  with self.lock: self.items[name]=data;self.revision+=1
 def start(self,force=False):
  with self.lock:
   if self.running or self.settings().get('enabled') is not True:return False
   self.running=True
  threading.Thread(target=self.run,args=(force,),daemon=True).start();return True
 def record_attempt(self,name):
  with self.lock:
   data=self.settings();data.setdefault('attempts',{})[name]=time.time()
   self.write_settings(data)
 def install(self,name,app,env):
  target=managed_binary(name);target.parent.mkdir(parents=True,exist_ok=True)
  package=SPECS[name][2]
  if package:
   npm=shutil.which('npm',path=env.get('PATH'))
   if not npm:raise ValueError('需要先安装官方 Node.js（包含 npm），然后点击重新检测')
   empty_config=PREFIX/name/'empty.npmrc'
   empty_config.write_text('')
   cmd=[npm,'install','--global','--prefix',str(PREFIX/name),'--registry=https://registry.npmjs.org/','--userconfig='+str(empty_config),'--globalconfig=/dev/null','--no-audit','--no-fund','--omit=dev',package]
   with tempfile.TemporaryFile() as log:
    proc=subprocess.Popen(cmd,env=env,cwd=str(Path.home()),stdin=subprocess.DEVNULL,stdout=log,stderr=log,start_new_session=True)
    try:code=proc.wait(timeout=600)
    except subprocess.TimeoutExpired:
     import signal
     os.killpg(proc.pid,signal.SIGTERM)
     try:proc.wait(timeout=5)
     except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
     raise ValueError('安装超时，可稍后重试')
    if code:raise ValueError(f'官方 npm 安装失败（退出码 {code}），请检查网络后重试')
  elif name=='cola':
   source=app/'Contents/Resources/cli/cola-cli.cjs'
   if not source.is_file():raise ValueError('当前 Cola 未附带 CLI，请在客户端启用 CLI')
   if not shutil.which('node',path=env.get('PATH')):raise ValueError('Cola CLI 需要 Node.js')
   if not target.exists():target.symlink_to(source)
  elif name=='agy':
   with tempfile.TemporaryDirectory() as work:
    script=Path(work)/'install.sh'
    subprocess.run(['/usr/bin/curl','--fail','--location','--proto','=https','--proto-redir','=https','--max-time','90','https://antigravity.google/cli/install.sh','-o',str(script)],env=env,check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=100)
    subprocess.run(['/bin/bash',str(script)],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=180)
  hit=self.executable(name,env=env)
  if not hit:raise ValueError('安装结束但未找到 CLI，请重新检测')
  subprocess.run([hit,'--version'],env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,check=True,timeout=20)
  return hit
 def run(self,force=False):
  try:
   env=self.environment();cfg=self.config()
   for name in SPECS:
    if self.settings().get('enabled') is not True: break
    entry=cfg.get('builtin',{}).get(name,{})
    app=find_app(name);hit=self.executable(name,entry.get('path',''),env=env)
    if entry.get('enabled') is False:
     self.set_item(name,state='disabled',message='已停用，不自动安装');continue
    if hit:
     self.set_item(name,state='installed',message='CLI 已安装；登录由官方客户端管理',path=hit);continue
    if not app:
     self.set_item(name,state='absent',message='未检测到桌面客户端，不自动安装');continue
    last=self.settings().get('attempts',{}).get(name,0)
    if not force and time.time()-last<86400:
     self.set_item(name,state='retry',message='上次自动安装未完成，可点击重新检测重试');continue
    self.set_item(name,state='installing',message='已检测到桌面客户端，正在安装官方 CLI')
    self.record_attempt(name)
    try:
     hit=self.install(name,app,env)
     self.set_item(name,state='installed',message='官方 CLI 已安装并自动接入；首次使用可能需要登录',path=hit)
    except Exception as error:
     self.set_item(name,state='failed',message=str(error)[:180])
  finally:
   with self.lock:self.running=False;self.revision+=1

def login_command(name,binary):
 return shlex.join([binary,*LOGIN_ARGS[name]]) if binary and name in LOGIN_ARGS else ''


def open_login(name, binary, env=None):
 if name not in LOGIN_ARGS or not binary:
  raise ValueError("未找到可登录的 CLI")
 # A fixed official executable + allowlisted arguments; never accept a shell command from HTTP.
 folder=PREFIX/name
 folder.mkdir(parents=True,exist_ok=True)
 login_dir=folder/'login-workspace'
 login_dir.mkdir(exist_ok=True)
 script=folder/'official-login.command'
 script.write_text("#!/bin/sh\ncd " + shlex.quote(str(login_dir)) + " || exit 1\n" +
                   'export PATH=/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:"$PATH"\n' +
                   "".join("export " + k + "=" + shlex.quote(v) + "\n" for k,v in (env or {}).items() if k.lower() in {'http_proxy','https_proxy','all_proxy','no_proxy'}) +
                   "printf '请完成官方登录。CodeBuddy CLI 如未自动弹出登录，请输入 /login。完成后回到小说工作台点击验证连接。\\n'\n" +
                   login_command(name,binary) + "\n")
 script.chmod(0o700)
 subprocess.run(['/usr/bin/open','-a','Terminal',str(script)],check=True,timeout=10)
 return {"ok":True,"message":"已打开官方登录终端；登录完成后点击验证连接"}
