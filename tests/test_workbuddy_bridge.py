import base64,json,sys,tempfile,unittest,urllib.request,urllib.error
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'assets'))
import workbuddy_bridge as wb

class FakeBroker:
 closed=False
 calls=[]
 def fetch(self,method,path,body=b'',headers=None):
  self.calls.append((method,path,body))
  data={'code':0,'data':{'models':[{'id':'auto','name':'Automatic'},{'id':'m1','name':'Model 1'},{'id':'disabled','disabled':True}], 'agents':[{'name':'cli','models':['auto','m1','disabled']}]}}
  return {'status':200,'headers':{'content-type':'application/json'},'body_b64':base64.b64encode(json.dumps(data if path.endswith('/models') else {'reply':'OK'}).encode()).decode()}
 def close(self):self.closed=True

class WorkBuddyTests(unittest.TestCase):
 def test_catalog_is_from_app_and_excludes_disabled(self):
  with patch.object(wb,'Broker',FakeBroker):d=wb.discover_models()
  self.assertEqual([m['id'] for m in d['models']],['auto','m1']);self.assertEqual(d['defaultModel'],'auto')
 def test_catalog_failure_never_falls_back_to_fabricated_models(self):
  b=FakeBroker();b.fetch=lambda *a,**k:{'status':401,'body_b64':''}
  with self.assertRaises(ValueError):wb.model_config(b)
 def test_proxy_is_loopback_authenticated_isolated_and_cleaned(self):
  with tempfile.TemporaryDirectory() as d:
   app=Path(d)/'WorkBuddy.app';folder=app/'Contents/Resources/app.asar.unpacked/cli';folder.mkdir(parents=True)
   (folder/'product.json').write_text(json.dumps({'models':[],'agents':[{'name':'cli','models':[]}]}))
   b=FakeBroker()
   with patch.object(wb,'Broker',return_value=b),patch.object(wb.cli_setup,'workbuddy_app',return_value=app):
    with wb.runtime({'PATH':'/usr/bin','CODEBUDDY_API_KEY':'must-not-inherit','OPENAI_API_KEY':'must-not-inherit'},'m1') as r:
     env=r['env'];url=env['CODEBUDDY_BASE_URL']+'/chat/completions';self.assertNotIn('CODEBUDDY_API_KEY',env);self.assertNotIn('OPENAI_API_KEY',env)
     self.assertNotEqual(env['CODEBUDDY_CONFIG_DIR'],str(Path.home()/'.workbuddy'))
     c=urllib.request.build_opener(urllib.request.ProxyHandler({}))
     for headers in [{},{'Authorization':'Bearer '+env['CODEBUDDY_AUTH_TOKEN'],'Origin':'http://evil.example'}]:
      with self.assertRaises(urllib.error.HTTPError) as error:c.open(urllib.request.Request(url,data=b'{}',headers=headers))
      self.assertEqual(error.exception.code,403)
     with c.open(urllib.request.Request(url,data=b'{}',headers={'Authorization':'Bearer '+env['CODEBUDDY_AUTH_TOKEN']})) as f:self.assertEqual(json.load(f)['reply'],'OK')
     port=urllib.parse.urlsplit(url).port;runtime_dir=env['CODEBUDDY_CONFIG_DIR']
    self.assertTrue(b.closed);self.assertFalse(Path(runtime_dir).exists())
    with self.assertRaises(urllib.error.URLError):c.open(url,timeout=1)
 def test_unlisted_model_is_rejected_before_starting_cli(self):
  with patch.object(wb,'Broker',FakeBroker),patch.object(wb.cli_setup,'workbuddy_app',return_value=Path('/fixture')):
   with self.assertRaisesRegex(ValueError,'模型不在'):
    with wb.runtime({},'invented'):pass
