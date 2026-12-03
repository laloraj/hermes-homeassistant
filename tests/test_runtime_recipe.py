"""PM intent schema/export/restore regressions, without network or live state."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from test_runtime import ADDON
import test_runtime as runtime
import addon_runtime


class RuntimeRecipe(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.source = self.home / 'agent-code'
        self.source.mkdir()
        (self.source / 'pm').mkdir()
        (self.source / 'pm/lock.json').write_text(json.dumps({'packages': {'node': {'version': '22.1'}}}))
        (self.source / 'pyproject.toml').write_text('[project]\nname="fixture"\n')
        self.state = addon_runtime.selection(self.home, self.source)
        self.state.mkdir(parents=True)
        self.environment = self.home / 'environments/old'
        (self.environment / 'bin').mkdir(parents=True)
        (self.environment / 'bin/python').touch()
        (self.state / 'facts.json').write_text(json.dumps({'packages': {'venv': {'extras': ['web', 'messaging'], 'environment': str(self.environment)}}}))
        (self.state / 'declined-extras.json').write_text('{"declined":["speech"]}')
        (self.home / 'tools').mkdir()
        (self.home / 'tools/facts.json').write_text('{"packages":{"node":{"version":"22.1","entry":"node-fixture"}}}')
        self.recipe = self.home / 'pm-reconstruction.json'
        addon_runtime.export_runtime_recipe(self.home, self.source, self.recipe)

    def tearDown(self):
        self.tmp.cleanup()

    def test_recipe_has_only_portable_intent_and_input_hashes(self):
        data = json.loads(self.recipe.read_text())
        self.assertEqual(data['extras'], ['messaging', 'web'])
        self.assertEqual(data['declined_extras'], ['speech'])
        self.assertEqual(data['tool_versions'], {'node': '22.1'})
        self.assertNotIn(str(self.home), self.recipe.read_text())
        self.assertNotIn('environment', self.recipe.read_text())
        self.assertEqual(self.recipe.stat().st_mode & 0o777, 0o600)
        self.assertEqual(data['source_input_sha256']['pyproject.toml'], hashlib.sha256((self.source / 'pyproject.toml').read_bytes()).hexdigest())

    def test_rebuild_uses_modern_bootstrap_and_explicit_extras_and_rekeys_declines(self):
        calls = []
        def run(args, **kwargs):
            calls.append((args, kwargs))
            return subprocess.CompletedProcess(args, 0)
        with patch.object(addon_runtime.subprocess, 'run', side_effect=run):
            addon_runtime.ensure_runtime(self.home, self.source, '/supported/python3.14')
        self.assertEqual([item[0][0] for item in calls], ['/supported/python3.14'] * 3)
        self.assertEqual(calls[1][0][1:], ['-m', 'pm.cli', 'install', 'node'])
        self.assertEqual(calls[2][0][1:], ['-m', 'pm.cli', 'install', '--extra', 'messaging', '--extra', 'web'])
        self.assertEqual(calls[2][1]['env']['HERMES_RUNTIME_DIR'], str(self.home / 'tools'))
        self.assertEqual(json.loads((self.state / 'declined-extras.json').read_text())['declined'], ['speech'])

    def test_stale_intent_self_heals_from_rebuilt_venv(self):
        """pm-reconstruction.json can drift (e.g. hand-edited, or a prior run that
        recorded extras before PM actually reconciled them). Once PM has rebuilt
        the venv, its selected extras are ground truth: adopt them into intent
        instead of crash-looping the add-on on every boot forever."""
        data = json.loads(self.recipe.read_text())
        data['extras'] = []
        self.recipe.write_text(json.dumps(data))

        def run(args, **kwargs):
            if args[1:3] == ['-m', 'pm.cli']:
                # PM did not converge to the stale empty-extras intent; the venv
                # still has its previously-installed extras.
                return subprocess.CompletedProcess(args, 0)
            return subprocess.CompletedProcess(args, 0)
        with patch.object(addon_runtime.subprocess, 'run', side_effect=run):
            addon_runtime.ensure_runtime(self.home, self.source, '/supported/python3.14')  # must not raise
        healed = json.loads(self.recipe.read_text())
        self.assertEqual(healed['extras'], ['messaging', 'web'])

    def test_source_and_tool_change_rebuilds_and_refreshes_intent(self):
        """In-app update: new source hashes AND new tool versions, venv not ready.
        Must rebuild from the new lock (not raise) and re-export intent."""
        (self.source / 'pyproject.toml').write_text('new revision')
        (self.source / 'pm/lock.json').write_text(json.dumps({'packages': {'node': {'version': '24.0'}}}))
        calls = []
        def run(args, **kwargs):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0)
        with patch.object(addon_runtime.subprocess, 'run', side_effect=run):
            addon_runtime.ensure_runtime(self.home, self.source, '/supported/python3.14')
        self.assertEqual(calls[1][1:], ['-m', 'pm.cli', 'install', 'node'])
        healed = json.loads(self.recipe.read_text())
        self.assertEqual(healed['tool_versions'], {'node': '22.1'})  # re-exported from tools/facts.json
        self.assertEqual(healed['source_input_sha256']['pyproject.toml'],
                         hashlib.sha256(b'new revision').hexdigest())
        self.assertEqual(healed['extras'], ['messaging', 'web'])

    def test_already_ready_environment_survives_an_in_app_source_update(self):
        """An in-app 'update Hermes' (Webapp self-update) can change pyproject.toml/
        uv.lock/pm/lock.json without going through the snapshot-backed safe-update
        path that refreshes pm-reconstruction.json. A stale intent's source hashes
        must not block boot when the already-selected venv is ready to serve."""
        (self.source / '.hermes/bin').mkdir(parents=True)
        (self.source / '.hermes/bin/hermes').touch()
        (self.home / 'tools/node-fixture').mkdir()
        (self.source / 'pyproject.toml').write_text('[project]\nname="fixture"\nversion="2"\n')
        with patch.object(addon_runtime.subprocess, 'run') as command:
            addon_runtime.ensure_runtime(self.home, self.source, '/must-not-be-used/python')  # must not raise
            command.assert_not_called()
        healed = json.loads(self.recipe.read_text())
        self.assertEqual(healed['source_input_sha256']['pyproject.toml'],
                          hashlib.sha256((self.source / 'pyproject.toml').read_bytes()).hexdigest())

    def test_drifted_venv_python_does_not_take_the_fast_path(self):
        """An in-app update can leave the venv's actual Python interpreter build
        different from what facts.json/pm-reconstruction.json recorded, without
        touching extras at all (e.g. venv reports 3.10.4 while the recipe still
        says 3.10.9). The path-existence check alone must not treat that as
        ready; a real version probe must force a rebuild instead of silently
        booting against a drifted interpreter."""
        (self.source / '.hermes/bin').mkdir(parents=True)
        (self.source / '.hermes/bin/hermes').touch()
        (self.home / 'tools/node-fixture').mkdir()
        data = json.loads(self.recipe.read_text())
        data['tool_versions']['python'] = '3.10.9'
        self.recipe.write_text(json.dumps(data))
        tools = json.loads((self.home / 'tools/facts.json').read_text())
        tools['packages']['python'] = {'version': '3.10.9', 'entry': 'node-fixture'}
        (self.home / 'tools/facts.json').write_text(json.dumps(tools))
        runtime.executable(self.environment / 'bin/python',
                            '#!/bin/sh\necho 3.10.4\n')
        calls = []
        def run(args, **kwargs):
            calls.append(args)
            if args[0] == str(self.environment / 'bin/python'):
                return subprocess.CompletedProcess(args, 0, stdout='3.10.4\n')
            return subprocess.CompletedProcess(args, 0)
        with patch.object(addon_runtime.subprocess, 'run', side_effect=run):
            addon_runtime.ensure_runtime(self.home, self.source, '/supported/python3.14')  # must not raise
        probe_calls = [c for c in calls if c[0] == str(self.environment / 'bin/python')]
        self.assertEqual(len(probe_calls), 1)
        install_calls = [c for c in calls if len(c) > 2 and c[1:3] == ['-m', 'pm.cli']]
        self.assertTrue(install_calls, 'drifted python must trigger a rebuild, not a silent fast-path boot')

    def test_matching_venv_python_still_takes_the_fast_path(self):
        """Same recipe/fixture shape as the drift test, but the probed version
        actually matches tool_versions['python']: must stay on the fast path
        (no PM rebuild) exactly like before this check existed."""
        (self.source / '.hermes/bin').mkdir(parents=True)
        (self.source / '.hermes/bin/hermes').touch()
        (self.home / 'tools/node-fixture').mkdir()
        data = json.loads(self.recipe.read_text())
        data['tool_versions']['python'] = '3.10.9'
        self.recipe.write_text(json.dumps(data))
        tools = json.loads((self.home / 'tools/facts.json').read_text())
        tools['packages']['python'] = {'version': '3.10.9', 'entry': 'node-fixture'}
        (self.home / 'tools/facts.json').write_text(json.dumps(tools))
        runtime.executable(self.environment / 'bin/python',
                            '#!/bin/sh\necho 3.10.9\n')
        def run(args, **kwargs):
            if args[0] == str(self.environment / 'bin/python'):
                return subprocess.CompletedProcess(args, 0, stdout='3.10.9\n')
            raise AssertionError(f'unexpected rebuild call: {args}')
        with patch.object(addon_runtime.subprocess, 'run', side_effect=run):
            addon_runtime.ensure_runtime(self.home, self.source, '/must-not-be-used/python')  # must not raise

    def test_old_bootstrap_is_rejected_not_tar_filter_patched(self):
        with patch.object(addon_runtime.subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'old-python')):
            with self.assertRaises(subprocess.CalledProcessError):
                addon_runtime.ensure_runtime(self.home, self.source, '/old/python3.11')
        self.assertNotIn('tf.extractall', (ADDON / 'hermes-safe-update.sh').read_text())

    def test_metacharacters_and_source_traversal_are_rejected(self):
        data = json.loads(self.recipe.read_text())
        data['extras'] = ['web; touch /bad']
        with self.assertRaises(ValueError):
            addon_runtime.validate(data)
        data['extras'] = ['web']
        data['source_input_sha256'] = {'../auth.json': 'a' * 64}
        with self.assertRaises(ValueError):
            addon_runtime.validate(data)

    def test_existing_modern_selection_does_not_rebuild(self):
        (self.source / '.hermes/bin').mkdir(parents=True)
        (self.source / '.hermes/bin/hermes').touch()
        (self.home / 'tools/node-fixture').mkdir()
        with patch.object(addon_runtime.subprocess, 'run') as command:
            addon_runtime.ensure_runtime(self.home, self.source, '/supported/python3.14')
            command.assert_not_called()

    def test_later_user_extras_and_declines_are_not_pinned_back_on_reboot(self):
        (self.source / '.hermes/bin').mkdir(parents=True)
        (self.source / '.hermes/bin/hermes').touch()
        (self.home / 'tools/node-fixture').mkdir()
        data = json.loads((self.state / 'facts.json').read_text())
        data['packages']['venv']['extras'].append('speech')
        (self.state / 'facts.json').write_text(json.dumps(data))
        (self.state / 'declined-extras.json').write_text('{"declined":[]}')
        with patch.object(addon_runtime.subprocess, 'run') as command:
            addon_runtime.ensure_runtime(self.home, self.source, '/must-not-be-used/python')
            command.assert_not_called()
        self.assertIn('speech', json.loads(self.recipe.read_text())['extras'])
        self.assertEqual(json.loads(self.recipe.read_text())['declined_extras'], [])


class SnapshotPM(unittest.TestCase):
    home: Path
    code: Path

    setUp = runtime.UpdateRig.setUp
    tearDown = runtime.UpdateRig.tearDown
    run_update = runtime.UpdateRig.run_update
    snapshot = runtime.UpdateRig.snapshot

    def test_rollback_restores_pm_intent_selection_and_declines(self):
        state = addon_runtime.selection(self.home, self.code)
        state.mkdir(parents=True)
        environment = self.home / 'environments/old'
        (environment / 'bin').mkdir(parents=True)
        (environment / 'bin/python').touch()
        (self.code / 'pm').mkdir(exist_ok=True)
        (self.code / 'pm/lock.json').write_text('{"packages":{},"fixture":"restored"}')
        # Include matching source inputs in the git revision restored by rollback.
        subprocess.run(['git', '-C', str(self.code), 'add', 'pm'], check=True)
        subprocess.run(['git', '-C', str(self.code), 'commit', '-qm', 'PM fixture'], check=True)
        (state / 'facts.json').write_text(json.dumps({'packages': {'venv': {'extras': ['web'], 'environment': str(environment)}}}))
        (state / 'declined-extras.json').write_text('{"declined":["speech"]}')
        snap = self.snapshot()
        (state / 'facts.json').write_text('{}')
        (state / 'declined-extras.json').write_text('{"declined":[]}')
        result = self.run_update('--rollback', str(snap))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads((self.home / 'pm-reconstruction.json').read_text())['extras'], ['web'])
        self.assertEqual(json.loads((state / 'declined-extras.json').read_text())['declined'], ['speech'])
        self.assertFalse((self.home / '.update-running').exists())

    def test_snapshot_exports_pm_intent_without_binaries(self):
        state = addon_runtime.selection(self.home, self.code)
        state.mkdir(parents=True)
        (state / 'facts.json').write_text(json.dumps({'packages': {'venv': {'extras': ['web'], 'environment': str(self.home / 'environments/private')}}}))
        (state / 'declined-extras.json').write_text('{"declined":["speech"]}')
        snap = self.snapshot()
        recipe = json.loads((snap / 'pm-reconstruction.json').read_text())
        self.assertEqual(recipe['extras'], ['web'])
        self.assertEqual(recipe['declined_extras'], ['speech'])
        self.assertNotIn(str(self.home), json.dumps(recipe))
        self.assertIn('pm-reconstruction.json', (snap / '.include').read_text().splitlines())
        self.assertFalse((snap / 'installs/fixture/environments').exists())


if __name__ == '__main__':
    unittest.main()
