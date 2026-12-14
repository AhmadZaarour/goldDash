# Deploy GoldDash from GitHub Actions

This workflow updates the existing Ubuntu Droplet at `lamsah.duckdns.org`.
It uses the backend checkout in `/opt/golddash`, the `golddash` systemd service, and
the local `golddash` PostgreSQL database. Caddy serves the frontend from
`/srv/golddash/web`.

## Configure the Droplet once

From a local checkout with this workflow, generate a dedicated SSH key and
transfer the public key and release script. Use the SSH identity that already
works for the `ahmad` account if your local SSH setup requires one.

```bash
ssh-keygen -t ed25519 -N '' -C golddash-github-actions -f "$HOME/.ssh/golddash-actions"
scp deploy/droplet-release.sh "$HOME/.ssh/golddash-actions.pub" ahmad@lamsah.duckdns.org:~/
```

On the Droplet, install the script and give the key access to that command.

```bash
sudo install -o root -g root -m 0755 ~/droplet-release.sh /usr/local/sbin/golddash-deploy
sudo adduser --system --group --no-create-home --home /var/lib/golddash-deploy \
  --shell /bin/sh golddash-deploy
sudo install -d -o root -g root -m 0755 /var/lib/golddash-deploy/.ssh
printf 'restrict,command="/usr/bin/sudo -n /usr/local/sbin/golddash-deploy" %s\n' \
  "$(cat ~/golddash-actions.pub)" |
  sudo tee /var/lib/golddash-deploy/.ssh/authorized_keys >/dev/null
sudo chmod 0644 /var/lib/golddash-deploy/.ssh/authorized_keys
sudo visudo -f /etc/sudoers.d/golddash-deploy
```

Add this rule in `visudo`. The empty argument string limits the rule to running
the script without command-line arguments.

```sudoers
golddash-deploy ALL=(root) NOPASSWD: /usr/local/sbin/golddash-deploy ""
```

Print the SSH host key from the trusted Droplet session. Use the full output
line as the Actions known-hosts value.

```bash
printf '%s ' lamsah.duckdns.org
sudo cat /etc/ssh/ssh_host_ed25519_key.pub
```

## Configure GitHub Actions

In **Settings → Environments**, select or create a client environment such as
`lamsah`. Allow deployments from the `test` branch and add these settings to that
environment.

| Setting | Type | Value |
| --- | --- | --- |
| `GOLDDASH_HOST` | Variable | `lamsah.duckdns.org` |
| `GOLDDASH_SSH_KNOWN_HOSTS` | Variable | The host key line from the Droplet |
| `GOLDDASH_DEPLOY_SSH_KEY` | Secret | The private key in your local `~/.ssh/golddash-actions` file |

## Run a release

Back up PostgreSQL and item photos before a release that changes the schema.
In **Actions → CI → Run workflow**, select `test`, enable deployment, and choose
the client environment. You can also dispatch it from a local checkout with the
GitHub CLI.

```bash
gh workflow run ci.yml --ref test -f deploy=true -f target_environment=lamsah
```

The deployment runs after all CI checks pass. The Droplet checks that the tested
commit is still the head of `test`, pauses the API while updating the checkout,
syncs dependencies, applies migrations, and restarts the service. It publishes
the new frontend after the backend becomes ready. The workflow then verifies
HTTPS readiness and checks that Caddy serves the built frontend. Regular pushes
still run CI without deploying.

If a release fails before the database revision changes, the script attempts to
restore the prior backend. If the revision changes, inspect the failed job and
`sudo journalctl -u golddash -n 60` before retrying or restoring from backup. The
workflow uses the existing `.env`, database, and photo directory.
