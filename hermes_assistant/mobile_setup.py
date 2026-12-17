#!/usr/bin/env python3
"""Mobile-access owner setup, run by run.sh (stdlib only, never prints secrets).

ensure URL : register the Nous sign-in callback if this box already has a Nous
             account. rc 0 registered, 2 no Nous account yet, 1 other failure.
login URL  : no Nous account yet. Start Nous device sign-in, publish its link and
             code to $HERMES_HOME/.mobile-login.json (shown only on the HA-admin
             panel, never on the public listener), and when an admin approves,
             register, then restart the gateway so the Webapp opens. The Nous
             account that approves becomes the one and only owner.
"""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

HOME = Path(os.environ.get('HERMES_HOME', '/data/hermes'))
HERMES = os.environ.get('HERMES_BIN', '/usr/local/bin/hermes')
S6_SVC = os.environ.get('S6_SVC', '/command/s6-svc')
SLOT = os.environ.get('GW_SLOT', '/run/hermes-service/gateway-default')
STATE = HOME / '.mobile-login.json'
MARK = HOME / '.mobile-registered-url'
OWNER = HOME / '.mobile-registered-account'
REGISTRATION = HOME / 'webapp' / 'sign-in-registration.json'
LOG = HOME / 'logs' / 'mobile-access.log'
RETRY = float(os.environ.get('MOBILE_RETRY_SECONDS', '5'))
OPEN_RE = re.compile(r'Open:\s*(https://\S+)')
CODE_RE = re.compile(r'enter code:\s*(\S+)')
NOT_SIGNED_IN = re.compile(r"not logged into Nous|no Nous account|free-tier", re.I)


def log(text):
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open('a') as stream:
        stream.write(time.strftime('%F %T ') + text + '\n')


def write_state(**data):
    tmp = STATE.with_suffix('.tmp')
    tmp.write_text(json.dumps(data))
    os.replace(tmp, STATE)


def hermes(*args, timeout=120):
    env = {**os.environ, 'HERMES_HOME': str(HOME), 'PYTHONUNBUFFERED': '1'}
    return subprocess.run([HERMES, *args], capture_output=True, text=True, timeout=timeout, env=env)


def nous_account():
    """Label (email) of the named Nous account Hermes is signed in with, else None.

    Reads only the label: never tokens. An anonymous guest session has no named account.
    """
    try:
        auth = json.loads((HOME / 'auth.json').read_text())
        if auth['providers']['nous']['client_id'] == 'nas-anonymous':
            return None
        return auth['credential_pool']['nous'][0]['label'] or None
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None


def registered(url, account):
    # `hermes webapp register` updates an existing client in place and keeps its OLD owner, so a
    # registration only counts when it was made for this URL by this very account.
    return (REGISTRATION.exists() and MARK.exists() and MARK.read_text() == url
            and OWNER.exists() and OWNER.read_text() == account)


def ensure(url):
    account = nous_account()
    if account is None:
        return 2
    if registered(url, account):
        return 0
    REGISTRATION.unlink(missing_ok=True)  # force a new client owned by the current account
    try:
        result = hermes('webapp', 'register', '--public-url', url)
    except (OSError, subprocess.SubprocessError) as error:
        log('register failed to run: %s' % type(error).__name__)
        return 1
    out = (result.stdout + result.stderr).strip()
    if result.returncode == 0:
        MARK.write_text(url)
        OWNER.write_text(account)
        STATE.unlink(missing_ok=True)
        log('registered %s for %s' % (url, account))
        return 0
    if NOT_SIGNED_IN.search(out):
        return 2
    log('register failed: ' + ' '.join(out.split())[-300:])
    return 1


def login(url):
    while True:
        env = {**os.environ, 'HERMES_HOME': str(HOME), 'PYTHONUNBUFFERED': '1'}
        proc = subprocess.Popen([HERMES, 'auth', 'add', 'nous', '--no-browser'], stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, env=env)
        link = code = None
        for line in proc.stdout:
            link = link or (OPEN_RE.search(line) or [None, None])[1]
            code = code or (CODE_RE.search(line) or [None, None])[1]
            if link and code and not STATE.exists():
                write_state(state='waiting', url=link, code=code, started=int(time.time()))
                log('waiting for an admin to approve Nous sign-in')
        approved = proc.wait() == 0
        if approved and ensure(url) == 0:
            subprocess.run([S6_SVC, '-r', SLOT], check=False)
            log('owner registered; gateway restarted')
            return 0
        pause = RETRY
        if approved:  # signed in, but Hermes holds no named account (anonymous guest session)
            write_state(state='error', message='That sign-in was an anonymous guest session, not a Nous '
                        'account. Sign in (a free Nous account is fine) and approve again.')
            pause = max(RETRY, 30)
        time.sleep(pause)
        STATE.unlink(missing_ok=True)  # expired or failed: a fresh code next round


def main(argv):
    if len(argv) != 3 or argv[1] not in ('ensure', 'login'):
        print(__doc__)
        return 64
    return {'ensure': ensure, 'login': login}[argv[1]](argv[2])


if __name__ == '__main__':
    sys.exit(main(sys.argv))
