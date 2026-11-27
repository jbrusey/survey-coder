# Deployment to cogentee

Connect with `ssh cogentee`. Survey Coder runs as `jamesb` from
`/home/jamesb/survey-coder` using the user systemd service `survey-coder.service`.
Use `systemctl --user`; ordinary deployments do not need sudo or Apache changes.

## Persistent configuration and data

- Public URL: `https://cogentee.coventry.ac.uk/survey-coder/`.
- Apache terminates HTTPS and forwards to `http://127.0.0.1:8001/`.
- The service starts `.venv/bin/python serve.py` in the deployment directory.
  This server-local launcher configures the HTTPS public origin, the
  `/survey-coder` base path, `survey_config.vllm.json`, and the coding worker.
  Keep the backend bound to loopback over HTTP and retain secure browser cookies.
- The live database is `/home/jamesb/survey-coder/data/web.sqlite3`, explicitly
  selected by `serve.py`. It contains users, password hashes, sessions, runs,
  uploaded files and results. Do not substitute the CLI's default database at
  `~/.survey-coder/web.sqlite3`.
- Preserve `data/`, `.env`, `serve.py`, server-specific configuration, and
  `~/.config/systemd/user/survey-coder.service`. Do not print credentials or
  include private data or generated password files in Git.

**Do not recreate users during deployment.** Updating the source and restarting
the service preserves their accounts and data. Run account creation or password
reset commands only when explicitly requested, targeting the live database with
`--database /home/jamesb/survey-coder/data/web.sqlite3` before the subcommand.

## Git checkout

Repository: `git@github.com:jbrusey/survey-coder.git`.
The live directory is a Git clone, migrated on 27 November 2026. It uses the local
branch `codex/cogentee-deployment`, based on `origin/main`, with a local commit
preserving person-name support that has not yet been committed upstream. Update
this branch by fetching and rebasing onto `origin/main`; do not switch directly
to `main` and lose the deployment commit. If a rebase conflicts, resolve it while
preserving the deployed functionality before restarting the service.

The pre-migration installation is retained at
`/home/jamesb/survey-coder-before-git-20261127`. Its database is a historical
snapshot, not the live database. Do not restore it over newer production data.
Private runtime files are excluded using the clone's `.git/info/exclude`.

Deploy changes that have been committed and pushed upstream; uncommitted local
workspace changes are not included in a Git deployment. Once the person-name
feature is integrated upstream, the deployment branch can be reconciled with
`main` deliberately.

## Routine update and restart

Inspect the remote working tree first. Resolve any tracked local changes
without discarding them before updating; do
not use `git reset --hard` or `git clean` on the deployment directory.

```bash
ssh cogentee 'bash -se' <<'SH'
cd /home/jamesb/survey-coder
git rev-parse --show-toplevel
git remote -v
test "$(git branch --show-current)" = codex/cogentee-deployment
test -z "$(git status --porcelain --untracked-files=no)"
git fetch origin
git rebase origin/main
/home/jamesb/.local/bin/uv sync --frozen --extra web --python 3.12
systemctl --user restart survey-coder.service
systemctl --user is-active survey-coder.service
curl --fail --silent --show-error \
  --retry 10 --retry-connrefused --retry-delay 1 \
  -H 'Host: cogentee.coventry.ac.uk' \
  http://127.0.0.1:8001/health/ready
SH
```

The Host header is required by the application's trusted-host checks. A successful
readiness check verifies the worker and configuration, not live model inference.
Also verify the public URL when reachable from an allowed network. Preserve any
Apache campus/VPN restrictions already configured.

If updating dependencies fails, do not restart into an incomplete environment.
If restart or readiness fails, inspect
`journalctl --user -u survey-coder.service -n 100 --no-pager` on cogentee and fix
the failure. Back up the live database before deploying a database migration;
never restore an older database merely to roll back application code.
