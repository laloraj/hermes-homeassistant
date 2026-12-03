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
if [ "${1:-}" = update ]; then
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
