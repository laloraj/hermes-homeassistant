"""Optional mobile access: config, nginx listener, readiness under the sign-in gate."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import yaml

ADDON = Path(__file__).resolve().parents[1] / 'hermes_assistant'
sys.path.insert(0, str(ADDON))
import addon_config  # noqa: E402
import addon_health  # noqa: E402

URL = 'https://hermes.example.com'


class MobileConfig(unittest.TestCase):
    def cfg(self, text, url=''):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'config.yaml'
            path.write_text(text)
            addon_config.configure(path, public_url=url)
            return yaml.safe_load(path.read_text())

    def test_on_sets_public_url_and_keeps_loopback(self):
        webapp = self.cfg('model: x\n', URL + '/')['webapp']
        self.assertEqual(webapp, {'enabled': True, 'host': '127.0.0.1', 'port': 9120, 'public_url': URL})

    def test_off_removes_stale_public_url_only(self):
        cfg = self.cfg('webapp:\n  public_url: https://old.example.com\nmodel: x\n')
        self.assertNotIn('public_url', cfg['webapp'])
        self.assertEqual(cfg['model'], 'x')

    def test_invalid_url_is_treated_as_off(self):
        for bad in ['http://hermes.example.com', URL + ':9120', URL + '/path', 'hermes.example.com',
                    'https://a b.example.com', 'https://localhost', 'https://x.example.com;y']:
            self.assertIsNone(addon_config.mobile_host(bad), bad)
            self.assertNotIn('public_url', self.cfg('model: x\n', bad)['webapp'])

    def test_nginx_proxies_only_the_webapp_for_that_host(self):
        conf = addon_config.mobile_nginx(URL)
        self.assertIn('server_name hermes.example.com;', conf)
        self.assertIn('return 444;', conf)  # other Hosts are dropped
        self.assertIn('proxy_pass http://127.0.0.1:9120;', conf)
        self.assertNotIn('terminal', conf)
        self.assertNotIn('/logs', conf)
        self.assertNotIn('recovery', conf)
        self.assertIsNone(addon_config.mobile_nginx('https://bad host'))

    def test_cli_writes_nginx_or_fails_without_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / 'mobile.conf'
            run = lambda url: subprocess.run([sys.executable, str(ADDON / 'addon_config.py'), '--public-url', url,
                                              '--write-nginx', str(out)]).returncode
            self.assertEqual(run('http://nope'), 1)
            self.assertFalse(out.exists())
            self.assertEqual(run(URL), 0)
            self.assertIn('hermes.example.com', out.read_text())


class GatedReadiness(unittest.TestCase):
    def serve(self, gated):
        login = b'<html><title>Sign in</title></html>'

        class H(BaseHTTPRequestHandler):
            def do_GET(self):
                routes = {'/api/health': (json.dumps({'ok': True, 'auth_required': gated}).encode(), 'application/json'),
                          '/api/status': (json.dumps({'gateway_running': True, 'gateway_state': 'running'}).encode(),
                                          'application/json'),
                          '/': (login, 'text/html')}
                body, kind = routes.get(self.path, (b'', 'text/plain'))
                self.send_response(200 if self.path in routes else 404)
                self.send_header('Content-Type', kind)
                self.end_headers()
                self.wfile.write(body)
            log_message = lambda *a: None
        server = ThreadingHTTPServer(('127.0.0.1', 0), H)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def test_gate_login_page_counts_as_ready_only_with_bundle(self):
        port = self.serve(True)
        with tempfile.TemporaryDirectory() as tmp:
            dist = Path(tmp) / 'dist'
            dist.mkdir()
            os.environ['WEBAPP_DIST'] = str(dist)
            self.addCleanup(os.environ.pop, 'WEBAPP_DIST', None)
            self.assertFalse(addon_health.readiness(tmp, port)['ready'])
            (dist / 'index.html').write_text('x')
            self.assertTrue(addon_health.readiness(tmp, port)['ready'])

    def test_ungated_login_page_is_still_not_ready(self):
        port = self.serve(False)
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(addon_health.readiness(tmp, port)['ready'])


class RunShWiring(unittest.TestCase):
    def test_syntax_and_defaults(self):
        subprocess.run(['bash', '-n', str(ADDON / 'run.sh')], check=True)
        cfg = yaml.safe_load((ADDON / 'config.yaml').read_text())
        self.assertIs(cfg['options']['mobile_access'], False)
        self.assertEqual(cfg['schema']['mobile_access'], 'bool?')
        self.assertIn('include /run/hermes-mobile/*.conf;', (ADDON / 'nginx.conf').read_text())


if __name__ == '__main__':
    unittest.main()
