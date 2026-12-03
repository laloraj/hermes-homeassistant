#!/usr/bin/python3
"""Portable PM intent and supported cold bootstrap; never copy managed binaries."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - bootstrap is always >=3.12; fallback keeps this importable in tests
    import tomli as tomllib


def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def selection(home, source):
    key = hashlib.sha256(str(Path(source).resolve()).encode()).hexdigest()[:16]
    return Path(home) / 'installs' / key


def validate(recipe):
    if recipe.get('schema') != 1:
        raise ValueError('unsupported PM intent schema')
    for key in ('extras', 'declined_extras'):
        values = recipe[key]
        if not isinstance(values, list) or any(not isinstance(v, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]*', v) for v in values):
            raise ValueError('invalid PM extras intent')
    for name, version in recipe['tool_versions'].items():
        if not re.fullmatch(r'[a-zA-Z0-9_-]+', name) or not isinstance(version, str) or not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9.+_*~-]{0,127}', version):
            raise ValueError('invalid PM tool intent')
    for name, digest in recipe['source_input_sha256'].items():
        if name not in ('pyproject.toml', 'uv.lock', 'pm/lock.json') or not re.fullmatch(r'[a-f0-9]{64}', digest):
            raise ValueError('invalid PM source intent')
    return recipe


def atomic_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(dir=path.parent, prefix='.pm-intent-')
    try:
        with os.fdopen(fd, 'w') as stream:
            json.dump(data, stream, indent=2)
            stream.write('\n')
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def export_runtime_recipe(home, source, target):
    """Same schema as the backups engine: portable extras/declines/versions/hashes."""
    home, source, target = map(Path, (home, source, target))
    if not (source / 'pm/lock.json').is_file():
        return False  # Pre-PM source cannot have matching modern reconstruction intent.
    state = selection(home, source)
    if not (state / 'facts.json').exists():
        existing = home / 'pm-reconstruction.json'
        if existing.exists():
            atomic_json(target, validate(load(existing)))
            return True
        return False  # Legacy pip install: no PM selection exists yet.
    facts = load(state / 'facts.json')
    declined = state / 'declined-extras.json'
    tools = home / 'tools/facts.json'
    recipe = {'schema': 1, 'extras': sorted(set(facts['packages']['venv']['extras'])),
              'declined_extras': sorted(set(load(declined).get('declined', []))) if declined.exists() else [],
              'tool_versions': {k: v['version'] for k, v in load(tools)['packages'].items() if v.get('version') is not None} if tools.exists() else {},
              'source_input_sha256': {name: hashlib.sha256((source / name).read_bytes()).hexdigest()
                                      for name in ('pyproject.toml', 'uv.lock', 'pm/lock.json') if (source / name).is_file()}}
    atomic_json(target, validate(recipe))
    return True


def available_extras(source):
    """Valid [project.optional-dependencies] keys in the current checkout, or
    None if pyproject.toml is missing/unreadable (caller should then skip
    filtering rather than wrongly treat every extra as stale)."""
    pyproject = Path(source) / 'pyproject.toml'
    if not pyproject.is_file():
        return None
    try:
        data = tomllib.loads(pyproject.read_text(encoding='utf-8'))
    except (tomllib.TOMLDecodeError, OSError):
        return None
    # No [project.optional-dependencies] table at all means this source doesn't
    # declare extras this way (or a minimal/legacy pyproject.toml); don't treat
    # every existing extra as stale just because the table is absent. A table
    # that IS present (even empty) is real information: use it.
    if 'optional-dependencies' not in data.get('project', {}):
        return None
    return set(data['project']['optional-dependencies'])


def drop_stale_extras(recipe, source):
    """A recipe extra the current source no longer defines (e.g. removed after
    an in-app update) must not fail every boot forever. Drop it, log a warning
    naming it, and keep the rest of the user's extras/declines intact."""
    valid = available_extras(source)
    if valid is None:
        return recipe
    stale = sorted(set(recipe['extras']) - valid)
    if stale:
        print(f"[addon-runtime] Dropping PM extras no longer defined by this source: {', '.join(stale)}",
              file=sys.stderr)
        recipe['extras'] = sorted(set(recipe['extras']) - set(stale))
    return recipe


def ensure_runtime(home, source, bootstrap):
    home, source = Path(home), Path(source)
    if not (source / 'pm/lock.json').is_file():
        raise ValueError('pre-PM source requires snapshot-backed upgrade: hermes-safe-update.sh --now (or auto_update_agent)')
    recipe_path = home / 'pm-reconstruction.json'
    if not recipe_path.exists():
        export_runtime_recipe(home, source, recipe_path)
    if not recipe_path.exists():
        # A relocated seed/legacy venv can be used without PM only on modern Python.
        python = source / 'venv/bin/python'
        result = subprocess.run([str(python), '-c', 'import sys; sys.exit(sys.version_info < (3,12))'], check=False) if python.exists() else None
        if result is not None and result.returncode == 0:
            return
        recipe = {'schema': 1, 'extras': ['all', 'messaging'], 'declined_extras': [],
                  'tool_versions': {}, 'source_input_sha256': {}}
        atomic_json(recipe_path, recipe)
    recipe = validate(load(recipe_path))
    # Check whether the venv PM already selected is ready to serve *before* trusting
    # the recipe's recorded source hashes/tool versions. A source update (e.g. the
    # Webapp's own in-app "update Hermes") can change pyproject.toml/uv.lock/pm/lock.json
    # out from under a pm-reconstruction.json written for the prior revision; if the
    # environment is already built and working, that stale intent must not block boot
    # forever — refresh it from current reality instead.
    state = selection(home, source)
    if (state / 'facts.json').exists():
        selected = load(state / 'facts.json')['packages']['venv']
        environment = Path(selected.get('environment', '/nonexistent'))
        tools_ready = not recipe['tool_versions']
        if (home / 'tools/facts.json').exists():
            installed = load(home / 'tools/facts.json')['packages']
            tools_ready = all(installed.get(name, {}).get('version') == version and
                              (home / 'tools' / installed[name].get('entry', '__missing__')).exists()
                              for name, version in recipe['tool_versions'].items())
        python_ready = True
        expected_python = recipe['tool_versions'].get('python')
        venv_python = environment / 'bin/python'
        if expected_python and venv_python.exists():
            # A path existing is not proof the interpreter inside it is the one PM
            # recorded as installed: an in-app update can leave a venv whose actual
            # Python build drifted from facts.json/pm-reconstruction.json without
            # touching extras at all, and nothing else here checks that drift.
            probe = subprocess.run([str(venv_python), '-c', 'import platform; print(platform.python_version())'],
                                    capture_output=True, text=True, timeout=30, check=False)
            actual_python = probe.stdout.strip()
            python_ready = probe.returncode == 0 and actual_python == expected_python
        if (environment.is_relative_to(home)
                and (environment / 'bin/python').exists() and (source / '.hermes/bin/hermes').exists()
                and tools_ready and python_ready):
            # Keep legitimate later PM extras/decline changes; intent is not a permanent pin.
            export_runtime_recipe(home, source, recipe_path)
            return
    # Source/tool pins are derived data, not user intent. An update (in-app, safe-update
    # or restore) legitimately changes the checkout, so never refuse to boot over them:
    # keep the user's extras/declines, take tool versions from the current source lock,
    # rebuild, and re-export the recipe afterwards.
    lock = load(source / 'pm/lock.json')
    recipe['tool_versions'] = {name: lock['packages'][name]['version'] for name in recipe['tool_versions']
                               if lock.get('packages', {}).get(name, {}).get('version')}
    recipe['source_input_sha256'] = {}
    # PM's tar extraction requires a modern bootstrap. Never patch out its filters.
    subprocess.run([bootstrap, '-c', 'import sys; sys.exit(sys.version_info < (3,12))'], check=True)
    env = {k: v for k, v in os.environ.items() if k not in ('VIRTUAL_ENV', 'PYTHONPATH', 'PYTHONHOME') and not k.startswith('HERMES_PM_')}
    env.update(HERMES_HOME=str(home), HERMES_RUNTIME_DIR=str(home / 'tools'))
    def command(args):
        subprocess.run([bootstrap, '-m', 'pm.cli', 'install', *args], cwd=source, env=env, check=True, timeout=1200)
    if recipe['tool_versions']:
        command(sorted(recipe['tool_versions']))
    state.mkdir(parents=True, exist_ok=True)
    atomic_json(state / 'declined-extras.json', {'schema': 1, 'declined': recipe['declined_extras']})
    recipe = drop_stale_extras(recipe, source)
    atomic_json(recipe_path, validate(recipe))
    command([flag for extra in recipe['extras'] for flag in ('--extra', extra)])
    # The rebuilt venv is ground truth: always adopt it (new source hashes, tool versions,
    # extras) into intent instead of crash-looping the add-on on every future boot.
    export_runtime_recipe(home, source, recipe_path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('export', 'ensure'))
    parser.add_argument('--home', required=True)
    parser.add_argument('--source', required=True)
    parser.add_argument('--target')
    parser.add_argument('--bootstrap', default=os.environ.get('HERMES_BOOTSTRAP_PYTHON', '/opt/hermes-agent-code/venv/bin/python'))
    args = parser.parse_args()
    if args.action == 'export':
        export_runtime_recipe(args.home, args.source, args.target)
    else:
        ensure_runtime(args.home, args.source, args.bootstrap)


if __name__ == '__main__':
    main()
