"""Regression fixtures use fake keys and temporary files only."""
import io
import tempfile
import unittest
import urllib.request
import urllib.error
from pathlib import Path
from unittest.mock import patch
from test_workbench import bridge, scaffold

class EngineSecurityTests(unittest.TestCase):
    def test_redirect_blocks_foreign_origin_and_downgrade(self):
        handler = bridge.SameOriginRedirectHandler()
        req = urllib.request.Request('https://api.example/v1/models', headers={'Authorization':'Bearer fixture'})
        for target in ['https://elsewhere.example/models', 'http://api.example/models', 'https://api.example:444/models']:
            with self.assertRaises(urllib.error.HTTPError):
                handler.redirect_request(req, None, 302, '', {}, target)
        redirected = handler.redirect_request(req, None, 302, '', {}, 'https://api.example:443/models')
        self.assertEqual(redirected.get_header('Authorization'), 'Bearer fixture')
        self.assertTrue(any(isinstance(h, bridge.SameOriginRedirectHandler) for h in bridge._urllib_opener({}, 'https://api.example').handlers))

    def test_private_permissions_preserved(self):
        with tempfile.TemporaryDirectory() as work:
            p = Path(work)/'private.md'
            for mode in [0o600, 0o640, 0o644]:
                p.write_text('old'); p.chmod(mode)
                bridge.library.atomic(p, 'new')
                self.assertEqual(p.stat().st_mode & 0o777, mode)
            p.unlink(); bridge.library.atomic(p, 'new')
            self.assertEqual(p.stat().st_mode & 0o777, 0o600)

    def test_upgrade_alias_rejects_external_symlink_before_app_writes(self):
        with tempfile.TemporaryDirectory() as work:
            root=Path(work)/'shelf'; root.mkdir()
            outside=Path(work)/'private'; outside.write_text('untouched')
            (root/'server.py').symlink_to(outside)
            with self.assertRaises(ValueError): scaffold.init_library(root, upgrade=True)
            self.assertEqual(outside.read_text(),'untouched')
            self.assertFalse((root/'小说台.html').exists())

    def test_gemini_repeated_deltas_are_not_deduplicated(self):
        obj={'type':'message','role':'assistant','delta':True,'content':'哈'}
        self.assertEqual(bridge._extract_stream_json_text(obj,'哈'),('哈',None))

    def test_api_sse_stream_preserves_repeated_text_and_draft(self):
        stream=io.BytesIO(b'data: {"choices":[{"delta":{"content":"OK"}}]}\n\ndata: {"choices":[{"delta":{"content":"OK"}}]}\n\ndata: [DONE]\n\n')
        events=[]
        with tempfile.TemporaryDirectory() as work, patch.object(bridge,'ROOT',Path(work)), patch.object(bridge,'child_environment',return_value={}), patch.object(bridge,'_urllib_opener') as opener:
            opener.return_value.open.return_value=stream
            result=bridge.stream_generate_api({'id':'fixture','baseUrl':'https://api.example/v1','defaultModel':'fixture'}, 'test',emit=lambda e,p:events.append((e,p)))
            self.assertEqual(result['text'],'OKOK')
            self.assertEqual((Path(work)/result['draftFile']).read_text(),'OKOK')
            self.assertEqual([p['text'] for e,p in events if e=='delta'],['OK','OK'])
