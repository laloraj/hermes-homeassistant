"""Optional mobile access: config, nginx listener, readiness under the sign-in gate."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import yaml

ADDON = Path(__file__).resolve().parents[1] / 'hermes_assistant'


def load(name):
    # Unique module names: other suites also import files called addon_*.py.
    spec = importlib.util.spec_from_file_location('mobile_test_' + name, ADDON / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


addon_config = load('addon_config')
addon_health = load('addon_health')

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


FAKE_HERMES = r"""#!/bin/bash
H="$HERMES_HOME"
if [ "$1 $2" = "webapp register" ]; then
  if [ -f "$H/.nous" ]; then echo "existed=$([ -f "$H/webapp/sign-in-registration.json" ] && echo 1 || echo 0)" >> "$H/register-log"; mkdir -p "$H/webapp"; echo "{}" > "$H/webapp/sign-in-registration.json"; echo "$4" > "$H/registered-with"; exit 0; fi
  echo "You're not logged into Nous Portal." >&2; exit 1
fi
if [ "$1 $2 $3" = "auth add nous" ]; then
  echo "Starting Hermes login via Nous Portal..."
  echo; echo "To continue:"; echo "  1. Open: https://portal.example/device?code=ABCD-1234"; echo "  2. If prompted, enter code: ABCD-1234"
  for i in $(seq 1 100); do [ -f "$H/.approve" ] && { touch "$H/.nous"; echo '{"credential_pool":{"nous":[{"label":"owner@example.com"}]},"providers":{"nous":{"client_id":"hermes-cli"}}}' > "$H/auth.json"; exit 0; }; sleep 0.1; done
  exit 1
fi
exit 2
"""


class OwnerSetup(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        (self.home / 'logs').mkdir()
        fake = self.home / 'fake-hermes'
        fake.write_text(FAKE_HERMES)
        fake.chmod(0o755)
        s6 = self.home / 'fake-s6'
        s6.write_text('#!/bin/bash\necho "$@" > "%s/s6-called"\n' % self.home)
        s6.chmod(0o755)
        self.env = {**os.environ, 'HERMES_HOME': str(self.home), 'HERMES_BIN': str(fake), 'S6_SVC': str(s6),
                    'GW_SLOT': '/slot', 'MOBILE_RETRY_SECONDS': '0.1'}

    def sign_in(self, label='owner@example.com', anonymous=False):
        (self.home / '.nous').touch()
        pool = [] if anonymous else [{'label': label}]
        client = 'nas-anonymous' if anonymous else 'hermes-cli'
        (self.home / 'auth.json').write_text(json.dumps(
            {'credential_pool': {'nous': pool}, 'providers': {'nous': {'client_id': client}}}))

    def registrations(self):
        log = self.home / 'register-log'
        return log.read_text().split() if log.exists() else []

    def run_cli(self, *args, **kw):
        return subprocess.run([sys.executable, str(ADDON / 'mobile_setup.py'), *args], env=self.env,
                              capture_output=True, text=True, timeout=30, **kw)

    def test_no_nous_account_means_no_owner_yet(self):
        self.assertEqual(self.run_cli('ensure', URL).returncode, 2)
        self.assertFalse((self.home / '.mobile-registered-url').exists())

    def test_existing_nous_account_registers_without_any_step(self):
        self.sign_in()
        self.assertEqual(self.run_cli('ensure', URL).returncode, 0)
        self.assertEqual((self.home / 'registered-with').read_text().strip(), URL)
        self.assertEqual((self.home / '.mobile-registered-url').read_text(), URL)

    def test_anonymous_guest_session_never_becomes_owner(self):
        self.sign_in(anonymous=True)
        self.assertEqual(self.run_cli('ensure', URL).returncode, 2)
        self.assertEqual(self.registrations(), [])

    def test_same_account_is_not_registered_twice(self):
        self.sign_in()
        self.assertEqual(self.run_cli('ensure', URL).returncode, 0)
        self.assertEqual(self.run_cli('ensure', URL).returncode, 0)
        self.assertEqual(self.registrations(), ['existed=0'])

    def test_different_account_gets_a_fresh_client(self):
        # `hermes webapp register` re-uses (updates) an existing client, which keeps the OLD owner.
        self.sign_in('old@example.com')
        self.assertEqual(self.run_cli('ensure', URL).returncode, 0)
        self.sign_in('nilesh@example.com')
        self.assertEqual(self.run_cli('ensure', URL).returncode, 0)
        self.assertEqual(self.registrations(), ['existed=0', 'existed=0'])  # old registration removed first
        self.assertEqual((self.home / '.mobile-registered-account').read_text(), 'nilesh@example.com')

    def test_pre_fix_install_without_account_record_is_re_registered_once(self):
        self.sign_in()
        self.assertEqual(self.run_cli('ensure', URL).returncode, 0)
        (self.home / '.mobile-registered-account').unlink()  # state written by releases before this fix
        self.assertEqual(self.run_cli('ensure', URL).returncode, 0)
        self.assertEqual(self.run_cli('ensure', URL).returncode, 0)
        self.assertEqual(self.registrations(), ['existed=0', 'existed=0'])

    def test_admin_approval_becomes_owner_and_opens_webapp(self):
        proc = subprocess.Popen([sys.executable, str(ADDON / 'mobile_setup.py'), 'login', URL], env=self.env)
        self.addCleanup(proc.kill)
        state = self.home / '.mobile-login.json'
        for _ in range(100):
            if state.exists():
                break
            time.sleep(0.1)
        info = json.loads(state.read_text())
        self.assertEqual((info['state'], info['code']), ('waiting', 'ABCD-1234'))
        self.assertTrue(info['url'].startswith('https://'))
        self.assertFalse((self.home / '.mobile-registered-url').exists())  # nobody is owner before approval
        (self.home / '.approve').touch()
        self.assertEqual(proc.wait(timeout=20), 0)
        self.assertEqual((self.home / '.mobile-registered-url').read_text(), URL)
        self.assertFalse(state.exists())
        self.assertEqual((self.home / 's6-called').read_text().split(), ['-r', '/slot'])


class Landing(unittest.TestCase):
    def render(self, home, url=URL):
        sys.path.insert(0, str(ADDON))  # webapp-ticket imports addon_health
        os.environ.update(HERMES_HOME=str(home), MOBILE_PUBLIC_URL=url)
        sys.modules.pop('webapp_ticket', None)
        spec = importlib.util.spec_from_file_location('webapp_ticket', ADDON / 'webapp-ticket.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.mobile_landing('/ing').decode()

    def test_states(self):
        import importlib.util  # noqa: F401
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.assertIn('one moment', self.render(home))
            (home / '.mobile-login.json').write_text(json.dumps(
                {'state': 'waiting', 'url': 'https://portal.example/d', 'code': 'AB-12'}))
            page = self.render(home)
            self.assertIn('AB-12', page)
            self.assertIn('https://portal.example/d', page)
            (home / '.mobile-registered-url').write_text(URL)
            page = self.render(home)
            self.assertIn('Open Hermes', page)
            self.assertIn('window.open("%s"' % URL, page)
            self.assertNotIn('window.open', self.render(Path(tmp) / 'nothing'))  # no owner yet: no auto-open
            self.assertNotIn('AB-12', page)  # code never shown once an owner exists


class RunShWiring(unittest.TestCase):
    def test_syntax_and_defaults(self):
        subprocess.run(['bash', '-n', str(ADDON / 'run.sh')], check=True)
        cfg = yaml.safe_load((ADDON / 'config.yaml').read_text())
        self.assertIs(cfg['options']['mobile_access'], False)
        self.assertEqual(cfg['schema']['mobile_access'], 'bool?')
        self.assertIn('include /run/hermes-mobile/*.conf;', (ADDON / 'nginx.conf').read_text())


if __name__ == '__main__':
    unittest.main()
