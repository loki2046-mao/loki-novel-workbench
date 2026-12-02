import sys,tempfile,unittest,json
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'assets'))
import cli_setup
class SetupTests(unittest.TestCase):
 def test_opt_in_required(self):
  with tempfile.TemporaryDirectory() as d:
   job=cli_setup.AutoSetup(Path(d),lambda *a,**k:None,lambda:{},lambda:{})
   self.assertFalse(job.start())
 def test_existing_disabled_missing_and_cooldown(self):
  with tempfile.TemporaryDirectory() as d:
   job=cli_setup.AutoSetup(Path(d),lambda n,*a,**k:'/bin/true' if n=='codex' else None,lambda:{},lambda:{'builtin':{'claude':{'enabled':False}}})
   job.file.write_text(json.dumps({'enabled':True}))
   with patch.object(cli_setup,'find_app',side_effect=lambda n:Path('/fixture') if n in ['claude','codex','gemini'] else None),patch.object(job,'install',return_value='/fixture/bin/gemini') as install:
    job.run();install.assert_called_once();self.assertEqual(install.call_args.args[0],'gemini')
    self.assertEqual(job.items['codex']['state'],'installed');self.assertEqual(job.items['claude']['state'],'disabled');self.assertEqual(job.items['agy']['state'],'absent')
    job.run();self.assertEqual(install.call_count,1);self.assertEqual(job.items['gemini']['state'],'retry')
 def test_failure_is_visible_and_does_not_stop_others(self):
  with tempfile.TemporaryDirectory() as d:
   job=cli_setup.AutoSetup(Path(d),lambda *a,**k:None,lambda:{},lambda:{})
   job.file.write_text(json.dumps({'enabled':True}))
   with patch.object(cli_setup,'find_app',return_value=Path('/fixture')),patch.object(job,'install',side_effect=ValueError('offline')):
    job.run();self.assertEqual(set(job.items),set(cli_setup.SPECS));self.assertTrue(all(v['state']=='failed' for v in job.items.values()));self.assertFalse(job.running)
 def test_login_shell_quoting(self):
  self.assertEqual(cli_setup.login_command('agy','/path with space/agy'),"'/path with space/agy' acp --login")
 def test_enable_and_disable_preserve_retry_state(self):
  with tempfile.TemporaryDirectory() as d:
   job=cli_setup.AutoSetup(Path(d),lambda *a,**k:None,lambda:{},lambda:{})
   job.set_enabled(True);job.record_attempt('gemini');job.set_enabled(False)
   self.assertFalse(job.snapshot()['enabled']);self.assertIn('gemini',job.settings()['attempts'])
   self.assertEqual(job.file.stat().st_mode & 0o777,0o600)
   with self.assertRaises(ValueError):job.set_enabled('true')
if __name__ == '__main__': unittest.main()
