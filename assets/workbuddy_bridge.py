"""WorkBuddy App local broker probe; account credentials stay inside the App.
Protocol reference: https://github.com/jiang198012/workbuddian (MIT).

MIT License

Copyright (c) 2025-2026 jiang198012
Copyright (c) 2025 ben4202121 (BuddyBridge: https://github.com/ben4202121/buddybridge)

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.

"""
import os,json,socket,secrets,hashlib,hmac,base64,struct,stat,threading,tempfile,re
from contextlib import contextmanager
from urllib.parse import urlsplit, parse_qs
import cli_setup
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer

class Broker:
 def __init__(self):
  p=Path.home()/'.workbuddy/wbipc/endpoint.json'
  parent=p.parent.lstat()
  if not stat.S_ISDIR(parent.st_mode) or parent.st_uid!=os.getuid() or stat.S_IMODE(parent.st_mode)!=0o700:raise ValueError('不可信本机连接目录')
  s=p.lstat()
  if s.st_size>4096:raise ValueError('本机连接元数据过大')
  if not stat.S_ISREG(s.st_mode) or s.st_uid!=os.getuid() or stat.S_IMODE(s.st_mode)!=0o600:raise ValueError('不可信本机连接元数据')
  m=json.loads(p.read_text());endpoint=m['endpoint'];ticket=m['ticket'].encode();del m
  short=lambda value,n:hashlib.sha1(value.encode()).hexdigest()[:n]
  expected=Path(tempfile.gettempdir())/('wb-'+short(str(os.getuid()),6))/short(str(Path.home()/'.workbuddy'),12)/'wbipc'
  if Path(endpoint).parent.resolve()!=expected.resolve() or not re.fullmatch(r'b-[a-f0-9]+\.sock',Path(endpoint).name):raise ValueError('本机连接地址不可信')
  s=Path(endpoint).lstat()
  if not stat.S_ISSOCK(s.st_mode) or s.st_uid!=os.getuid():raise ValueError('不可信本机 socket')
  self.c=socket.socket(socket.AF_UNIX);self.c.settimeout(60);self.c.connect(endpoint);self.f=self.c.makefile('rwb');self.lock=threading.Lock();self.serial=0
  b64=lambda x:base64.urlsafe_b64encode(x).decode().rstrip('=')
  nonce=b64(secrets.token_bytes(16))
  def proof(side,sn):
   data=b''.join(struct.pack('>I',len(v.encode()))+v.encode() for v in [side,'1',endpoint,nonce,sn])
   return b64(hmac.new(ticket,data,hashlib.sha256).digest())
  self.send(dict(type='session_hello',protocol_min=1,protocol_max=1,client_nonce=nonce,ticket_id=hashlib.sha256(ticket).hexdigest()[:16],client=dict(kind='loki-workbench',id='loki-workbench',version='1')))
  ch=self.recv()
  if ch.get('type')!='session_challenge' or not hmac.compare_digest(ch['server_proof'],proof('wbipc-s',ch['server_nonce'])):raise ValueError('WorkBuddy 握手校验失败')
  self.send(dict(type='session_prove',client_proof=proof('wbipc-c',ch['server_nonce'])))
  ack=self.recv();del ticket
  if ack.get('type')!='session_hello_ack' or 'wb.request' not in ack.get('pipes',[]):raise ValueError('WorkBuddy 未开放请求通路')
  pipe=self.rpc('broker/GetPipe',{'pipe':'wb.request'})
  if pipe.get('channel')!='c:wb.request' or 'http.fetch' not in pipe.get('methods',[]):raise ValueError('WorkBuddy 请求通路不可用')
 def send(self,d):self.f.write(json.dumps(d).encode()+b'\n');self.f.flush()
 def recv(self):
  raw=self.f.readline(1048577)
  if not raw or len(raw)>1048576:raise ValueError('本机通信响应无效或过大')
  return json.loads(raw)
 def rpc(self,method,params):
  with self.lock:
   self.serial+=1;i=self.serial;self.send(dict(jsonrpc='2.0',id=i,method=method,params=params,mode='call'))
   while True:
    d=self.recv()
    if d.get('id')==i:
     if 'error' in d:raise ValueError('WorkBuddy 本机调用失败：'+str(d['error'].get('code','unknown')))
     return d['result']
 def fetch(self,method,path,body=b'',headers=None):
  params=dict(method=method,path=path,headers=headers or {'Accept':'application/json'})
  if body:params['body_b64']=base64.b64encode(body).decode()
  return self.rpc('c:wb.request/http.fetch',params)
 def close(self):
  try:self.c.shutdown(socket.SHUT_RDWR)
  except OSError:pass
  self.f.close();self.c.close()

def model_config(broker):
 response=broker.fetch('GET','/console/enterprises/personal/models')
 if response.get('status')!=200:raise ValueError('WorkBuddy App 模型查询失败，请确认 App 已登录')
 raw=base64.b64decode(response.get('body_b64',''),validate=True)
 if len(raw)>655360:raise ValueError('WorkBuddy 模型目录过大')
 root=json.loads(raw);data=root.get('data',{})
 if root.get('code')!=0:raise ValueError('WorkBuddy App 模型目录不可用')
 source=data.get('models',[]);agents=data.get('agents',[])
 if not isinstance(source,list) or len(source)>512:raise ValueError('WorkBuddy 模型目录无效')
 cli=next((a for a in agents if a.get('name')=='cli'),{})
 ids=cli.get('models',[])
 if not ids or len(ids)>256 or any(not isinstance(i,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',i) for i in ids):raise ValueError('WorkBuddy 可用模型列表无效')
 by_id={m.get('id'):m for m in source if isinstance(m,dict) and not m.get('disabled')}
 ids=[i for i in ids if i in by_id]
 if not ids:raise ValueError('WorkBuddy 账号没有可用模型')
 return source,ids


def discover_models():
 b=Broker()
 try:
  models,ids=model_config(b);names={m.get('id'):m.get('name',m.get('id')) for m in models}
  return dict(models=[dict(id=i,name=str(names.get(i,i))) for i in ids],defaultModel=ids[0])
 finally:b.close()


@contextmanager
def runtime(base_env, model=''):
 app=cli_setup.workbuddy_app()
 if not app:raise ValueError('未找到 WorkBuddy App')
 b=Broker();http=None
 try:
  models,ids=model_config(b)
  if model and model not in ids:raise ValueError('所选模型不在 WorkBuddy App 当前模型目录中')
  product=json.loads((app/'Contents/Resources/app.asar.unpacked/cli/product.json').read_text())
  # Only model capabilities and IDs are imported; endpoints/auth remain App-owned.
  fields={'id','name','vendor','maxInputTokens','maxOutputTokens','maxAllowedSize','temperature','top_p','top_k','repetition_penalty','supportsImages','supportsReasoning','supportsToolCall','onlyReasoning','disabledMultimodal','canDisableThinking','credits','reasoning','contextWindow','relatedModels'}
  installed={m['id']:m for m in product.get('models',[])}
  for m in models:
   if m.get('id') in ids:installed[m['id']]={**installed.get(m['id'],{}),**{k:v for k,v in m.items() if k in fields}}
  product['models']=list(installed.values())
  for a in product.get('agents',[]):
   if a.get('name')=='cli':a['models']=ids
  nonce=secrets.token_hex(32)
  class H(BaseHTTPRequestHandler):
   def log_message(self,*a):pass
   def do_POST(self):self.forward()
   def do_GET(self):self.forward()
   def forward(self):
    if not hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+nonce) or self.headers.get('Origin'):self.send_error(403);return
    try:
     size=int(self.headers.get('Content-Length','0'));url=urlsplit(self.path)
     if size<0 or size>655360 or url.scheme or url.netloc or not re.fullmatch(r'/[A-Za-z0-9_./-]*',url.path) or '..' in url.path.split('/'):self.send_error(400);return
     r=b.fetch(self.command,self.path,self.rfile.read(size),{k:v for k,v in self.headers.items() if k.lower() in ['content-type','accept']})
     body=base64.b64decode(r['body_b64'],validate=True);status=int(r['status'])
     if not 200<=status<=599 or 300<=status<400 or len(body)>655360:raise ValueError('App 响应无效')
     ctype=r.get('headers',{}).get('content-type','application/json')
     if '\r' in ctype or '\n' in ctype:raise ValueError('响应头无效')
     self.send_response(status);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    except Exception:self.send_error(422,'WorkBuddy App request failed')
  http=ThreadingHTTPServer(('127.0.0.1',0),H);threading.Thread(target=http.serve_forever,daemon=True).start();origin='http://127.0.0.1:'+str(http.server_port)
  with tempfile.TemporaryDirectory(prefix='loki-workbuddy-runtime-') as directory:
   env={k:v for k,v in base_env.items() if not k.startswith(('CODEBUDDY_','WORKBUDDY_','ACC_','ANTHROPIC_','OPENAI_'))}
   product.update(endpoint=origin,networkEnvironment='external',authentication={'type':'custom-token','attributes':{'tokenType':'bearerToken','token':nonce}})
   env.update(ELECTRON_RUN_AS_NODE='1',CODEBUDDY_FORCE_LITE_WB_BUNDLE='1',CODEBUDDY_CONFIG_DIR=directory,WORKBUDDY_CONFIG_DIR=directory,CODEBUDDY_AUTH_TOKEN=nonce,CODEBUDDY_BASE_URL=origin+'/v2',CODEBUDDY_INTERNET_ENVIRONMENT='external',CODEBUDDY_CREDENTIALS_IN_MEMORY='1',CODEBUDDY_DISABLE_LOCAL_STORAGE='1',CODEBUDDY_DISABLE_PRODUCT_CACHE='1',CODEBUDDY_DISABLE_CUSTOM_MODELS_FILE='1',CODEBUDDY_API_KEY_DISABLED='1',CODEBUDDY_API_KEY_HELPER_DISABLED='1',CODEBUDDY_MAX_RETRIES='0',DISABLE_AUTOUPDATER='1',DISABLE_TELEMETRY='1',ACC_PRODUCT_CONFIG_V3=json.dumps(product))
   yield dict(binary=str(app/'Contents/MacOS/Electron'),env=env,entry=str(app/'Contents/Resources/app.asar/cli/dist/codebuddy-lite-wb.mjs'))
 finally:
  b.close()
  if http:http.shutdown();http.server_close()
