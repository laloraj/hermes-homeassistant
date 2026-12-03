#!/bin/bash
# Prefer PM's supported bootstrap/selected environment; never execute PM with system Python.
set -u
home="${HERMES_HOME:-/data/hermes}"
source="${AGENT_DIR:-${home}/agent-code}"
[ -d "$source" ] || source=/opt/hermes-agent-code

# Every `hermes ...` call the gateway/chat/agent makes — including whatever runs
# when the user clicks "Update" in chat — goes through this dispatcher first.
# Core Hermes's own bare `hermes update` git-pulls in place with no snapshot, no
# Webapp rebuild, no health check and no rollback: none of this add-on's
# specifics. Intercept it here so the single in-app action is always the safe
# wrapper underneath; there is no second update mechanism for the user to know
# about or trigger manually. `--help`/`--dry-run`/anything else still passes
# through untouched so `hermes update --help` keeps working normally.
#
# hermes-safe-update.sh's own do_update() calls back into this launcher
# (via $HERMES_BIN) to run core's REAL updater once it's safe to do so — that
# inner call sets HERMES_SAFE_UPDATE_INTERNAL=1 so it isn't redirected again,
# which would otherwise deadlock on the outer invocation's own update lock
# ("another safe update/rollback is running") and fail every single update.
if [ "${1:-}" = update ] && [ "${HERMES_SAFE_UPDATE_INTERNAL:-}" != 1 ]; then
    shift
    case "${1:-}" in
        --help|-h|--dry-run) ;;  # inspection only: let core answer it directly
        *) exec /usr/local/bin/hermes-safe-update.sh --now ;;
    esac
    set -- update "$@"
fi

if [ -x "$source/.hermes/bin/hermes" ]; then
    exec "$source/.hermes/bin/hermes" "$@"
elif [ -x "$source/venv/bin/python" ]; then
    exec "$source/venv/bin/python" "$source/hermes" "$@"
else
    printf '%s\n' 'Hermes runtime unavailable; use /recovery/ and restore PM intent.' >&2
    exit 127
fi
