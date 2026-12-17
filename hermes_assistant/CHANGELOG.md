# Changelog

## fork (laloraj) 1.11.1 — Mobile access follows the signed-in Nous account

- Turning mobile access on (or restarting with it on) now checks which Nous account Hermes is signed in with. If the Webapp's sign-in client was created under a different account (for example the anonymous guest session), it is replaced with a new client owned by the current account. Before, the old client was kept and signing in with the right account failed with "not a member of this agent team".
- An anonymous guest session can no longer become the owner; the add-on asks for a real Nous sign-in instead.
- Installs from before this release re-register once on first start.

## fork (laloraj) 1.11.0 — Optional mobile app access through your Cloudflare Tunnel

- New options `mobile_access` (default **off**) and `mobile_public_url`. Off changes nothing.
- On: a dedicated listener on container port 9121 serves only the Webapp (no terminal, logs or recovery) and drops any other Host name. It is not published to your network; point your Cloudflare Tunnel add-on at `http://<this add-on's hostname>:9121`, with no Access app on that hostname.
- Sign-in is Nous Portal OAuth and admits only the one Nous account that approves. If the box has no Nous account yet, the HA panel (admin-only, never the public listener) shows a one-time approval link and code; the add-on then registers the callback and restarts the gateway itself. A free named Nous account works; an anonymous guest session is refused.
- Health/readiness understands the sign-in gate (it no longer follows the sign-in redirect off-box). The panel shows an "Open Hermes" link, and tries to open it in a new tab (browsers may block that until pop-ups are allowed for Home Assistant).
- Turning the option off removes `webapp.public_url` again, restoring the one-use-link panel.
- **Security:** the panel/recovery/terminal listener (8787) now accepts only HA's Ingress/Supervisor gateway (172.30.32.2) and the container itself; before, other add-ons on the Supervisor network could reach the root terminal.
- **Removed options:** `enable_terminal` (the setup/recovery terminal is always on, admin-only) and `auto_update_agent` (update with the in-app Update button, by asking the agent, or `hermes-safe-update.sh --now`; the safe updater and `--rollback` are unchanged). A preserved pre-PM (Python 3.11) checkout is no longer migrated automatically at boot; run `hermes-safe-update.sh --now` in the terminal.

## fork (laloraj) 1.10.7 — In-app Hermes updates restart the gateway themselves

- The gateway now runs as a real s6 service slot (`/run/hermes-service/gateway-default`) instead of a bare bash loop. Hermes' own update and `hermes gateway restart` find that slot, restart the gateway through s6 and verify it, so an in-app update ends with a live gateway on the new code and no "gateway_restart still owed ... recover with `hermes gateway restart`" notice. The old loop was invisible to Hermes, which stopped the gateway as an unsupervised "manual" process and reported no successor.
- The update/bootstrap hold (`.update-running`, `.bootstrap-lock`) is unchanged: the slot's run script waits while either exists. The gateway is relaunched 3s after any exit, as before.
- Verified on the beta add-on with a real update (v0.23.6 -> v1.0.4) and a stale-gateway update run: "default (pid ...) up to date", no owed restart.

## fork (laloraj) 1.10.6 — Stale PM extras, null watch_entities, and timezone derived from HA

- **Boot blocker:** `ensure_runtime` replayed `pm-reconstruction.json`'s recorded `extras` verbatim into `pm.cli install --extra ...`. If the source drops an extra (e.g. a removed `wecom` extra), every boot failed with `Extra \`wecom\` is not defined in any project's optional-dependencies table` and the gateway stayed held (`Runtime reconstruction failed; gateway held`). `ensure_runtime` now validates recipe extras against the current source's `[project.optional-dependencies]` before installing, drops any that no longer exist (logging a warning naming them), and re-exports the recipe. A missing/unparseable `pyproject.toml`, or one with no `optional-dependencies` table at all, skips filtering.
- **HA platform crash:** `run.sh`'s initial `config.yaml` write emitted `watch_entities:` with no items when the `watch_entities` option is empty, which YAML parses as `null`. The adapter's `extra.get('watch_entities', [])` only defaults a *missing* key, not one present with value `None`, causing `TypeError: 'NoneType' object is not iterable` and `adapter_unavailable`. `run.sh` now writes `watch_entities: []` explicitly when empty; `addon_config.py` also normalizes an existing null `watch_entities`/`watch_domains`/`ignore_entities` to `[]` on every boot, so already-affected installs self-heal without a manual `hermes config set`.
- **Removed the `timezone` add-on option.** Timezone is now derived automatically from the Home Assistant host via Supervisor's `/info` API (`bashio::info.timezone`), falling back to UTC if that call fails. One less thing to configure, and it can no longer drift from the actual HA host timezone.
- Added `StaleExtras` tests in `test_runtime_recipe.py` and two new `ConfigTests` cases; full suite passes (50 tests, 1 pre-existing skip).

## fork (laloraj) 1.10.4 — Updates can no longer block boot over stale PM pins

- Third fix for the same symptom (gateway/Webapp not starting after an in-app Hermes update until `pm-reconstruction.json` was deleted by hand). 1.10.3 only skipped the check when the old venv was still ready; when the update changed the source/tool lock *and* the venv needed rebuilding, `ensure_runtime` still raised `PM intent does not match restored source`.
- Source hashes and tool versions in `pm-reconstruction.json` are now treated as derived data: on mismatch, `ensure_runtime` keeps the user's extras/declines, takes tool versions from the current `pm/lock.json`, rebuilds, and always re-exports the recipe from the rebuilt environment. It no longer raises on source/tool/extras drift.
- Replaced the old "mismatch fails" test with `test_source_and_tool_change_rebuilds_and_refreshes_intent`; full suite passes (47 tests, 1 skip).

## fork (laloraj) 1.10.3 — Survive an in-app source update, not just a drifted selection

- Fix a second way the Webapp got stuck on `/recovery/` "build-failed": the Webapp's own in-app "update Hermes" prompt updates `/data/hermes/agent-code` (pyproject.toml/uv.lock/pm/lock.json) directly. That path doesn't go through `hermes-safe-update.sh`'s snapshot step that refreshes `pm-reconstruction.json`, so the recorded source hashes/tool versions go stale and `ensure_runtime` raised `PM intent does not match restored source; restore matching revision first` on every boot, with the add-on container itself still reporting "Running" the whole time.
- `ensure_runtime` now checks whether the already-selected venv is ready to serve *before* trusting the recipe's recorded source hashes/tool versions, same as it already did for a drifted extras selection (1.10.2). If ready, it refreshes `pm-reconstruction.json` from current reality and continues instead of raising.
- Added `test_already_ready_environment_survives_an_in_app_source_update`; full suite (47 tests, 1 pre-existing skip) passes.

## fork (laloraj) 1.10.2 — Self-heal a stale PM intent instead of crash-looping

- Fix the Webapp getting permanently stuck on the `/recovery/` "build-failed" page after `pm-reconstruction.json` (the recorded package-selection intent) drifted from the venv PM actually rebuilt — e.g. intent recorded `extras: []` while the real installed venv had `extras: ["all"]`. `ensure_runtime` only ever regenerated that file when it was *missing*, so once it went stale it re-raised `PM rebuilt extras do not match intent` on every boot forever, with no automatic recovery.
- `ensure_runtime` now treats the rebuilt venv's actual selected extras as ground truth on a post-install mismatch: it re-exports `pm-reconstruction.json` from the real state and continues, instead of raising. A manual recovery previously required deleting `pm-reconstruction.json` by hand in the recovery Terminal and restarting the add-on; this is no longer necessary.
- No changes to extras/decline semantics, source-hash/tool-version verification, or the pre-PM snapshot-upgrade path — only the final post-rebuild comparison self-heals instead of failing hard.

## fork (laloraj) 1.10.1 — Faster Git update checks

- Fix the observed Settings/About update-check timeout on an existing large partial checkout by bundling checksum-pinned Git 2.55.0 in both image build paths. A read-only comparison on the affected checkout reduced a stalled Git probe from over 25 seconds to 0.003 seconds; the complete source check finished in 1.29 seconds fresh and 0.075 seconds cached. The old Debian Git already backports no-lazy-fetch support, so this is a measured performance fix, not a claim that its version lacks that feature. Git is built in an isolated Bookworm stage against Bookworm libraries; compiler/header packages are not copied into the runtime image. HTTPS transport and normal in-place Hermes updates remain available.
- Keep partial-clone behavior and the upstream runtime-downgrade guard intact. No custom Hermes UI or source patches, and no changes to personal data, update-channel preferences or recovery/rollback behavior.
- Native amd64 and aarch64 image certification now requires a real blobless-clone missing-target test with no lazy fetch, plus forced and cached authenticated Settings/About update-check HTTP requests within the browser's 30-second budget using offline fixture release inputs. Cached checks must still enforce downgrade refusal.

## fork (laloraj) 1.10.0 — Webapp-only reliability release

- **One Hermes UI:** the gateway Webapp is the only chat/settings interface. Removed classic WebUI installation, startup, updates, options and proxy routes. Existing `/data/hermes/webui` chats and `/data/hermes/webui-app` are kept untouched; no migration or deletion is performed. Retired bookmarks open recovery, not classic WebUI.
- **Recovery without the agent:** `/recovery/` is served directly by nginx, with independent terminal and allowlisted logs plus rollback instructions. It works when the gateway, provider, Webapp build, ticket helper or optional integrations fail. No custom Hermes UI is installed. Recovery starts before slow bootstrap/update work.
- **Real readiness:** `/ready` requires gateway HTTP health, Webapp HTML and a served JavaScript bundle. `/health` adds a bounded 15-minute initial startup/update grace; once ready, ordinary failures are not hidden by grace. Neither is satisfied by classic WebUI or an open nginx port.
- **No hidden WebUI Python:** add-on configuration uses system Python with explicit `python3-yaml` in both image paths. YAML writes are atomic; malformed configuration is not overwritten.
- **Safer updates:** check the update command's exit status, rebuild the Webapp, require strict Webapp readiness before success, keep the configured API inference check, serialize updater/rollback, stop only this home's gateway, and refuse a corrupt snapshot. Failure returns nonzero and reports whether rollback actually restored readiness.
- **Legacy migration:** preserved pre-PM/Python-3.11 checkouts can use one-shot `auto_update_agent` or recovery-terminal `hermes-safe-update.sh --now` without first reconstructing a runtime they do not support. After a successful snapshot, migration fetches the latest upstream main and reconstructs PM with the image's supported Python bootstrap, never the old pip updater. Snapshots retain tracked local code edits as well as personal state. Failed migration restores legacy code/data without attempting unsupported Webapp/gateway commands; recovery stays available for retry, with no stale PM recipe or updater-lock trap. Legacy rollback intentionally holds the gateway until migration succeeds.
- **Data recovery:** consistent SQLite snapshots include WAL-only transactions and profile databases. Snapshot/restore includes memories, wiki, skills, scripts, cron, config/auth, existing plugins (including Copilot), old classic chats, and expanded backup selections. Portable PM intent (extras, declines, tool versions and source hashes) and small selection metadata are kept without copying runtime binaries. Startup/rollback reconstruct missing environments using the image’s Python 3.14; unsafe tar-filter compatibility patching is removed. Optional include paths are honored too. The last three complete snapshots are retained. Stop other CLI writers before manual rollback.
- **Fresh installs:** both build paths seed Webapp-capable Hermes v0.22.6 with explicit Python 3.14; in-place Hermes upgrades remain supported. The retag patch removes only unused image `/opt/hermes-webui`, never `/data`. Both architectures must pass a real fresh-mirror/build/gateway/ticket smoke before either image is published.
- Vaultwarden remains a separate add-on. Bitwarden and HA MCP integration failures do not block recovery or the Hermes gateway.
- Tests cover readiness/startup grace, missing bundles, ticket failures, independent nginx/terminal/log recovery, update/build/health failures, SQLite integrity and personal data/plugin restoration. The isolated real PM cold-rebuild test recreated all 13 selected extras and eight tools, passed cold imports, and proved a no-bootstrap second run. Container smoke is a release gate; it cannot run on the HAOS development host without Docker.

## fork (laloraj) 1.9.1 — 2026-11-04

- **Fix: Bitwarden did not start at boot in 1.9.0.** The add-on's start-up PATH has no `/usr/sbin`, so the small
  local TLS front could not find `nginx` and the Bitwarden step reported "could not start the local TLS shim".
  Fixed; verified with the add-on's exact boot PATH (login, unlock and listing the vault items all work).

## fork (laloraj) 1.9.0 — 2026-11-04

- **New: Bitwarden password manager, set up by the add-on itself.** The add-on now ships the Bitwarden CLI (`bw`).
  Fill in `bitwarden_email` and `bitwarden_master_password` in the add-on Configuration tab and, on every start, it
  points the CLI at your vault, logs in and unlocks it. Hermes jobs then read the logins that already exist in your
  vault (`export BW_SESSION=$(bw-session); bw get password <item>`), so recurring tasks need no help from you. A site
  that is not in the vault yet needs one entry from you; it is saved to the vault for every later run.
- **No DNS or AdGuard dependency.** Leave `bitwarden_server` empty and the add-on finds the Vaultwarden add-on on this
  Home Assistant and talks to it over the private add-on network. The CLI refuses plain `http://` servers, so the
  add-on runs a small loopback-only TLS front for that case. For any other server, enter a host name or URL
  (`https://` with a valid certificate) in `bitwarden_server`.
- Each new option has help text on the Configuration tab (server and API key are optional).
- Two-step login: add `bitwarden_client_id` / `bitwarden_client_secret` (personal API key). The master password is
  still needed to unlock.
- The master password is stored in a file readable only by root (`/data/hermes/secrets/bw_master`), like the other
  secrets, and is never written to the log. Leave the options empty and Bitwarden stays off.
- This does not change the browser extension, which still needs an HTTPS address of its own.

## fork (laloraj) 1.8.2 — 2026-11-03

- **Fix: the add-on kept running the OLD Hermes code after an update, and the Webapp never started.** The gateway
  was started as a bare `hermes` with the agent virtualenv first on PATH. That entry point imports Hermes from the
  image's baked-in copy, not from the updated checkout, so after `auto_update_agent` the version reported by the
  CLI was new but the running gateway (and any `hermes` typed in the Terminal tab or run by the agent) was still
  the old release. The gateway and every bare `hermes` now use the updater-maintained launcher
  (`/usr/local/bin/hermes`), the terminal PATH puts it first, and `venv/bin/hermes` is repaired at every boot and
  after every update to hand off to it.
- Consequence for updates: the post-update health check now exercises the new code.

## fork (laloraj) 1.8.1 — 2026-11-03

- **Fix: the Webapp front page did not come up after the 1.8.0 update.** The boot steps that enable and build the
  Webapp called `hermes` from the agent virtualenv, whose launcher predates the updater and does not know the
  `webapp` command, so the Webapp stayed off and `/` fell back to the classic WebUI. They now use the launcher
  the updater maintains (`/usr/local/bin/hermes`). Steps are logged to `/data/hermes/logs/webapp-build.log`.

## fork (laloraj) 1.8.0 — 2026-11-03

**The Hermes Webapp is now the add-on's front page.** Opening the add-on panel signs you in and lands in the
Webapp (the browser version of Hermes Desktop, served by the gateway). No button, no sign-in page.

- **Front page:** `/` signs you in to the Webapp automatically. HA Ingress is the gate; the add-on publishes no ports.
- **Classic WebUI kept as a fallback** at `<panel URL>/old/`. Old bookmarks to other paths still reach it.
- **Setup terminal unchanged** at `/terminal/`.
- **Self-healing:** if the Webapp is not ready, `/` redirects to `/old/`; while its bundle builds you get a short
  retry page with a link to the classic WebUI.
- **Boot:** turns on `webapp.enabled` (only if this Hermes has the Webapp; never overwrites your host/port) and
  builds the browser bundle in the background (about 1.5 min the first time, instant afterwards).
- **Needs Hermes v0.22.6 or newer.** On older Hermes the front page falls back to `/old/` automatically.
- **nginx workers now run as root.** The Webapp only accepts a sign-in from a connection owned by the Hermes user.
- Chat history from the classic WebUI is not shown in the Webapp (memory, wiki, skills, cron are unaffected).

## fork (laloraj) 1.7.0 — 2026-11-03

**Safe in-place Hermes updates.** Your memory, wiki, skills, scripts, settings and databases are kept.

- **`auto_update_agent` is now one-shot:** turn it on, restart the add-on, Hermes updates once and the option
  switches itself back off. It used to retry on every restart and fail.
- **Each update:** snapshot first (databases copied with SQLite's backup API), update, restart, then a real model
  call as the health check. If anything fails, it rolls back the code, config and databases automatically.
- **Telegram message** with the result: updated, already up to date, or rolled back.
- **Also runnable by hand** in the Terminal tab: `hermes-safe-update.sh --now` (update) or `--rollback`.
- **Fixes the two things that broke the old toggle:** no `main` branch on the pinned checkout, and the add-on's old
  Python failing the new package installer. The Copilot provider plugin is installed if your config uses it.
- Keeps the 3 newest snapshots in `/data/hermes/backups/pre-update/`.
- Leave `auto_update_webui` off; it was not changed or tested.

## fork (laloraj) 1.6.12 — 2026-10-18

- Start and respawn the messaging gateway (API server on 8642) from run.sh.
- Use http://homeassistant:8123 instead of homeassistant.local when a user token is set.

## fork (laloraj) 1.6.11 — 2026-10-17

- **retag.yml**: image is now upstream 1.6.8 plus our patched `nginx.conf`
  (1.6.10 only changed source; the retagged image still had the button).

## fork (laloraj) 1.6.10 — 2026-10-17

- **nginx.conf**: removed the injected floating "Setup Terminal" button.
  The terminal is still reachable at `terminal/`.

## fork (laloraj) 1.6.9 — 2026-10-17

- **config.yaml**: `hassio_api: true` and `hassio_role: manager`, so Hermes can
  start/stop/update add-ons and read logs via the Supervisor API. Version bumped
  so Supervisor offers the update.
- **image**: now `ghcr.io/laloraj/{arch}-hermes-assistant`; `.github/workflows/retag.yml`
  copies the upstream nuttaruj 1.6.8 image to the fork tag (no rebuild).

## fork (laloraj) — 2026-10-17

Fork-only change, not from upstream nuttaruj/hermes-homeassistant.

- **config.yaml**: added `homeassistant_config:rw` and `addons:rw` to `map:`,
  mounting HA core's real `/config` (configuration.yaml, automations.yaml,
  etc.) and the `/addons` store into the container so Hermes can read/write
  them directly. Upstream only maps `addon_config:rw` and `share:rw`.

## 1.6.8 — 2026-08-15

Close the two gaps 1.6.7's respawn supervisor could not cover.

- **config.yaml**: the watchdog probe was `tcp://[HOST]:[PORT:8787]/`,
  which resolves to a bare 0.5s socket connect against port 8787 — nginx.
  nginx stays up whether or not the webui behind it on 8788 is alive, so
  the probe reported healthy for as long as the container ran. It is now
  `http://[HOST]:[PORT:8787]/health`, which traverses nginx to the webui
  and counts any status >= 300 as a failure, so a dead backend surfaces
  as nginx's 502.

  This also covers the one failure the respawn supervisor structurally
  cannot see: a webui that **hangs** rather than exits. The process never
  dies, so no loop notices, but the probe's 10s timeout does.

  The `watchdog:` key only supplies the probe target — arming it is a
  per-installation toggle that defaults to **off**. Turn it on at
  Settings → Add-ons → Hermes Assistant → Watchdog.

- **Dockerfile**: pin `HERMES_AGENT_REF` to `v2026.8.13` instead of
  tracking `main`. A floating ref meant every rebuild seeded a different
  agent version, so two users on the same add-on version could be running
  different software, and an upstream cosmetic change could turn the build
  red without anything here changing — which is exactly what happened when
  v0.20.1 renamed `hermes --version`'s "Project:" label and broke the CI
  smoke test. Anyone who wants newer can still set `auto_update_agent:
  true`, which runs `hermes update` against the /data mirror at boot.

## 1.6.7 — 2026-08-15

Fix the add-on going permanently dead after Hermes restarts itself.

- **run.sh**: `server.py` was launched with a bare `&` and nothing ever
  supervised it — the file contained no `wait` and no `trap`, and the
  captured `WEBUI_PID` was only ever used in a log line. Because the
  container's lifecycle is bound to the `exec`'d nginx, a webui that
  exited left the add-on reporting `started` with a dead UI forever.
  It now runs under a respawn supervisor: relaunch after 2s, and on
  five exits inside 30s back off 5s → 10s → … → 300s so a
  deterministic startup crash can't spin the CPU.

  Note for future edits: the `set +e` inside that subshell is load
  bearing. The bashio shebang wrapper turns on `errexit`, `errtrace`,
  `nounset`, `pipefail` and `inherit_errexit` before this script is
  sourced, and a `while` loop *body* is not an errexit-exempt context —
  without it the supervisor dies on the first non-zero exit and the
  original bug comes back, minus the log lines.

- **run.sh**: a `SIGTERM` trap tears the supervisor down on add-on stop.
  webui installs no signal handler of its own, so it dies with status
  143 on shutdown, which an untrapped loop would read as a crash and
  respawn mid-teardown. The backoff sleeps in the background and is
  `wait`ed on, so the trap fires during a backoff instead of being
  deferred until the sleep returns.

- **run.sh**: correct the file header's process tree. It claimed
  `PID 1 = nginx`; PID 1 is actually s6-svscan from the HA base image's
  `/init` entrypoint, and the container halts when the s6 CMD (this
  script → nginx) returns. The wrong model in that comment is what
  hid this bug.

## 1.6.6 — 2026-05-27

Smooth-out pass — kill three known friction points around webui
self-updates:

- **Dockerfile**: stop writing `api/_version.py` after the git clone.
  That single-line override is what made the in-app "Update" banner
  fail with `Updated but stash pop failed — manual merge needed`.
  webui derives its version from git tags / package metadata on its
  own, so the manual write was unnecessary in the first place.
- **run.sh mirror**: after copying `/opt/hermes-webui` to
  `/data/hermes/webui-app`, run `git reset --hard HEAD && git clean -fd`
  to guarantee the working tree starts clean. Defensive against any
  future addon-side edits that might sneak into a tracked path.
- **run.sh `auto_update_webui`**: before `git pull --ff-only`, drop
  any stale stash and reset the working tree. The addon never
  preserves tracked-file edits, so there is nothing to lose — and
  this turns a fragile pull into one that recovers from prior
  conflicts on its own.

## 1.6.5 — 2026-05-27

- **Hotfix**: webui showed `AIAgent not available — check that
  hermes-agent is on sys.path` (and earlier
  `ModuleNotFoundError: No module named 'dotenv'`) the moment the
  user tried to chat. Two venvs were diverging: the agent's venv
  at `/data/hermes/agent-code/venv` had hermes-agent + every
  transitive dep; the webui's own venv at
  `/data/hermes/webui-app/.venv` was minimal (pyyaml + cryptography).
  Setting `HERMES_WEBUI_PYTHON` to the agent venv fixes the
  import path with no extra install step.

## 1.6.4 — 2026-05-27

- Terminal welcome message simplified: leads with `hermes setup` as
  the single, platform-neutral entry point. No provider-specific
  CLI helpers, no Mac-bridge workaround — those favoured one OS and
  cluttered the message.
- DOCS: removed the "Claude Max users — OAuth credentials" Mac-bridge
  section. The bridge code path in run.sh is kept (it's harmless when
  the file isn't present) but is no longer documented as a primary
  workflow.

## 1.6.3 — 2026-05-27

- **Claude Max bridge**: when `/config/claude_credentials.json` is
  present, run.sh now mirrors it to `~/.claude/.credentials.json` —
  the path Hermes' webui onboarding wizard polls. The
  "Login with Claude Code" button picks it up immediately instead of
  waiting forever.
- Terminal welcome message rewritten: leads with the
  `hermes setup` + API-key path (works in every container), explains
  why the in-container `claude` OAuth flow doesn't work (no system
  keychain → keytar fails), and documents the Mac-bridge workaround.
- DOCS: "Claude Max users" section rewritten to match reality
  (in-container `claude login` does not work; only the bridge does).
- Confirmed via live debugging: claude-code v2.1.x on Linux requires
  libsecret/keytar to save OAuth tokens. Without it the wizard polls
  `~/.claude/.credentials.json` forever because nothing writes there.

## 1.6.2 — 2026-05-27

- Terminal welcome message + DOCS now list provider CLI helpers
  for the major options Hermes' setup wizard already supports:
  - Anthropic Claude Code (`npx -y @anthropic-ai/claude-code`)
  - OpenAI Codex (`npx -y @openai/codex login`)
  - Google Gemini (`npx -y @google/gemini-cli auth`)
  - GitHub Copilot (`gh extension install github/gh-copilot`)
  - Aider (`pip install --user aider-chat`)
  - Ollama (`curl https://ollama.com/install.sh | sh`)
  Nothing is pre-installed — `npx` from the bundled Node.js bin
  fetches whatever the user picks on demand.

## 1.6.1 — 2026-05-27

- **Dropped ttyd basic-auth + `terminal_password` option entirely**.
  The terminal binds 127.0.0.1 inside the container and is reachable
  only through HA Ingress, which is itself gated by HA login +
  `panel_admin: true`. Anyone who can open the panel is already a
  verified HA admin; the extra password prompt added zero security
  and a real UX speed bump. Setup Terminal button now drops the user
  straight into a shell.

## 1.6.0 — 2026-05-27

- **Removed pre-installed Claude Code CLI** from the image. Baking
  `@anthropic-ai/claude-code` in biased the add-on toward one
  provider; the underlying Hermes Agent supports many (Anthropic,
  OpenAI, Google, local models, …) and `hermes setup` is the
  provider-neutral entry point.
- Image shrinks by ~50 MB.
- Claude Max users can still get the OAuth flow on demand inside
  the setup terminal — the bundled Node.js install gives `npx`
  out of the box:
  ```
  npx -y @anthropic-ai/claude-code setup-token
  ```
- Terminal welcome message rewritten to lead with `hermes setup`
  and the multi-provider flow.

## 1.5.4 — 2026-05-27

- **Hotfix**: addon panel showed "refused to connect" inside the HA
  Ingress iframe even though direct access to the Ingress URL worked.
  Root cause confirmed by live browser inspection:
  HA wraps the addon iframe with `sandbox=""` (most restrictive),
  which assigns it a **null origin**. webui replies with
  `X-Frame-Options: SAMEORIGIN`, the browser then compares
  null != `http://<ha-host>:8123` → **refuses to render the frame**.
  nginx now strips `X-Frame-Options` and `Content-Security-Policy`
  from upstream responses before passing them through, so HA's
  sandboxed iframe can embed the panel normally.

## 1.5.3 — 2026-05-27

- **Hotfix**: webui rendered "127.0.0.1:8788" in its HTML
  (`host:port` startup banner echoed into the page), which the
  browser inside the HA Ingress iframe tried to load directly and
  got "192.168.x.x refused to connect" — that loopback only exists
  inside the addon container.
- Bind the webui to `0.0.0.0:8788` again. webui then falls back to
  `window.location` for self-references and Ingress proxying works
  end-to-end. nginx still talks to it through `127.0.0.1:8788`
  internally (0.0.0.0 bind accepts loopback connections too).

## 1.5.2 — 2026-05-27

- Removed `anthropic_api_key` add-on option. Provider credentials
  belong in the setup terminal (`hermes setup` / `claude setup-token`)
  which writes to `/data/hermes/.env` and persists across boots.
- **Critical fix**: `/data/hermes/.env` was being truncated on every
  start, which wiped any provider keys the user had set via
  `hermes setup`. The add-on now only rewrites the keys it owns
  (`HASS_TOKEN`, `HASS_URL`, `CLAUDE_CODE_OAUTH_TOKEN`) and leaves
  everything else intact.

## 1.5.1 — 2026-05-27

- MCP endpoint switched from the legacy SSE path
  (`/mcp_server/sse` with `transport: sse`) to the **Streamable HTTP**
  path (`/api/mcp`) — the transport HA core marks as primary
  (`STREAMABLE_API` in `homeassistant/components/mcp_server/http.py`).
  Matches the path used by OpenClaw's auto-config for HA MCP.
  Hermes defaults to `streamable_http` transport when `url:` is set
  and no `transport:` key is present (see `tools/mcp_tool.py`).

## 1.5.0 — 2026-05-27

- **Auto-configures HA Core's MCP Server as a Hermes MCP source**
  (`auto_configure_mcp: true` by default).
  Rewrites the `mcp_servers.homeassistant` entry in
  `/data/hermes/config.yaml` on every boot using the resolved
  `HASS_URL` + token, so the rotating `SUPERVISOR_TOKEN` stays
  fresh and the agent has direct access to all HA entities and
  services as MCP tools.
  Requires the "MCP Server" integration enabled in HA
  (Settings → Devices & Services → Add Integration).
  Set `auto_configure_mcp: false` to opt out and manage the
  `mcp_servers:` section by hand.
- `config.yaml` is now chmod 600 (contains the bearer token).

## 1.4.0 — 2026-05-27

- **Setup terminal moved inside the addon panel**. A floating "Setup
  Terminal" button is injected at the bottom-right of the Web UI; click
  it and the same Ingress iframe navigates to `/terminal/` — no need
  to remember an IP:port URL.
- nginx multiplexes both services behind the single Ingress port:
  - `/` → Web UI (127.0.0.1:8788)
  - `/terminal/` → ttyd (127.0.0.1:7681, `--base-path /terminal/`)
- `terminal_password` is now optional (HA Ingress + `panel_admin: true`
  is the primary auth; the password adds defense in depth).
- LAN port mapping (7681) **removed** — the terminal is reachable
  only via the HA addon panel, never from the LAN.

## 1.3.0 — 2026-05-27

- **Pre-installed `claude` CLI** (`@anthropic-ai/claude-code`) via the
  bundled Node.js install. `claude setup-token` works in the setup
  terminal out of the box — no `npx`/`npm install` required.
- Terminal welcome message lists both Hermes and Claude commands.
- DOCS: added `panel_iframe` snippet for adding the setup terminal as
  a sidebar tab in HA (user-side YAML, no addon change).

## 1.2.2 — 2026-05-27

- **Removed `webui_password` option**. The webui post-login redirect
  generated a `Location: /` header — relative to the Ingress iframe
  root, which the browser resolved against the HA host, bouncing the
  user to the HA dashboard inside the addon iframe.
  HA Ingress is now the only auth layer for the Web UI (panel is
  already admin-only via `panel_admin: true`). The redirect path no
  longer exists because there is no login form to redirect from.
- `terminal_password` remains required — the setup terminal is still
  exposed on LAN port 7681 via the ports mapping.

## 1.2.1 — 2026-05-27

Two bug fixes from the first real-world install — both caused a
container restart loop (~7 s per cycle):

- **Webui bound 127.0.0.1 inside the container** — Ingress and the
  HA watchdog reach the container via its bridge-network IP, not its
  loopback. Bind 0.0.0.0 now. The port is still not in `ports:`, so
  the addon does NOT expose the Web UI to the LAN — only the Ingress
  proxy can reach it.
- **bootstrap.py exits after spawning the server in the background**.
  PID 1 in the container terminated → Supervisor restarted → loop.
  Replaced with direct `server.py` invocation so the webui itself is
  PID 1 and stays in the foreground.

## 1.2.0 — 2026-05-27

- Pre-built multi-arch images published to
  `ghcr.io/nuttaruj/{arch}-hermes-assistant`
- First install drops from ~10–15 min (local Dockerfile build) to
  ~1–2 min (HA pulls the prebuilt image)
- Dockerfile + build.yaml retained as fallback when the registry image
  is unreachable

## 1.1.0 — 2026-05-26

- **In-place updates without re-pushing the add-on**:
  - First boot mirrors agent (`/opt/hermes-agent-code` →
    `/data/hermes/agent-code`) and Web UI (`/opt/hermes-webui` →
    `/data/hermes/webui-app`) with venv shebang fix-up
  - `hermes update` and `git pull` writes now persist across container
    restarts and image rebuilds
- New options: `auto_update_agent` and `auto_update_webui` —
  run upstream updates automatically on every container start
- `/usr/local/bin/hermes` dispatcher prefers the mirrored install,
  falls back to the image seed during first boot
- `.git` history retained for both repos (shallow clone for webui;
  full clone for agent — required by `hermes update`)
- `backup_exclude` paths updated to skip the new venv locations

## 1.0.0 — 2026-05-26

Initial release.

- Hermes Agent (NousResearch) + hermes-webui pinned to v0.51.137
- HA Ingress for Web UI panel, `panel_admin: true`
- Bundled `ttyd` setup terminal for `hermes setup` (any LLM provider)
- Optional Claude OAuth credentials loader (`/config/claude_credentials.json`)
- Optional `ANTHROPIC_API_KEY` baked into `.env` from add-on options
- Home Assistant platform integration via Supervisor proxy
  (`homeassistant_api: true`, auto `SUPERVISOR_TOKEN`) — no LLA token required
- Pre-baked Hermes agent (multi-stage build) — no first-run download
- HA watchdog on Web UI `/health` endpoint, container HEALTHCHECK
- `backup_exclude` for regenerable venv (~300MB saved per backup)
- Multi-stage Dockerfile, no compilers in runtime image
- Persistent state under `/data/hermes/` (`.env` mode 600)
- amd64 + aarch64
