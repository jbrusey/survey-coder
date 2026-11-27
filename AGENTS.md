# Deployment to cogentee

Connect with `ssh cogentee`. The application checkout is `~/survey-coder` on the
server. The user systemd service is `survey-coder.service`; use
`systemctl --user`. Ordinary deployments need neither sudo nor Apache changes.

## Persistent configuration and data

- Public URL: `https://cogentee.coventry.ac.uk/survey-coder/`.
- Apache terminates HTTPS and forwards to `http://127.0.0.1:8001/`.
- The service starts `.venv/bin/python serve.py` in the checkout. This local
  launcher configures the public HTTPS origin, `/survey-coder` base path,
  `survey_config.vllm.json`, and coding worker. Keep the HTTP backend on loopback
  and retain secure browser cookies.
- The live database is `~/survey-coder/data/web.sqlite3`, selected by `serve.py`.
  It contains accounts, password hashes, sessions, runs, uploads and results.
  Do not substitute the CLI default at `~/.survey-coder/web.sqlite3`.
- Preserve `data/`, `.env`, `serve.py`, server-specific configuration, and
  `~/.config/systemd/user/survey-coder.service`. Private runtime files are
  excluded using the checkout's `.git/info/exclude`. Never commit credentials,
  generated password files or survey data.

**Do not recreate accounts during deployment.** Source updates and service
restarts preserve existing accounts and data. Create accounts or reset passwords
only when explicitly requested. For such operations, pass
`--database "$HOME/survey-coder/data/web.sqlite3"` before the CLI subcommand.
Do not include actual account identifiers or personal names in documentation;
use placeholders when examples need them.

## Git checkout

Deploy from `main` using the checkout's configured `origin` remote. Changes must
be committed and pushed upstream before deployment; uncommitted workspace edits
are not included in a Git update.

The original installation is retained at `~/survey-coder-before-git-20261127`.
Its database is a historical snapshot, not the live database. Do not restore it
over newer production data.

## Routine update and restart

Inspect the remote working tree first. Resolve tracked local changes without
discarding them. Do not use `git reset --hard` or `git clean` in the deployment
checkout.

```bash
ssh cogentee 'bash -se' <<'SH'
cd "$HOME/survey-coder"
git remote -v
test "$(git branch --show-current)" = main
test -z "$(git status --porcelain --untracked-files=no)"
git pull --ff-only origin main
"$HOME/.local/bin/uv" sync --frozen --extra web --python 3.12
systemctl --user restart survey-coder.service
systemctl --user is-active survey-coder.service
curl --fail --silent --show-error \
  --retry 15 --retry-connrefused --retry-delay 1 \
  -H 'Host: cogentee.coventry.ac.uk' \
  http://127.0.0.1:8001/health/ready
SH
```

The Host header is required by the trusted-host checks. Readiness verifies the
worker and configuration, not live model inference. Also verify the public URL
when reachable from an allowed network. Preserve Apache campus/VPN restrictions.

If dependency sync fails, do not restart into an incomplete environment. If
restart or readiness fails, inspect
`journalctl --user -u survey-coder.service -n 100 --no-pager` on cogentee and fix
the failure. Back up the live database using SQLite's backup API before a schema
migration. Never restore an older database merely to roll back application code.
