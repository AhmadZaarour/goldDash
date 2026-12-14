#!/usr/bin/env bash
set -euo pipefail
umask 022

app_dir=/opt/golddash
web_dir=/srv/golddash/web
uv=/var/lib/golddash/.local/bin/uv
repo=https://github.com/AhmadZaarour/goldDash.git

if (( EUID != 0 )); then
    echo 'Run the installed release script with sudo.' >&2
    exit 1
fi

exec 9>/run/lock/golddash-deploy.lock
if ! flock --nonblock 9; then
    echo 'A GoldDash deployment is already running.' >&2
    exit 1
fi

if ! IFS= read -r revision || [[ ! "$revision" =~ ^[0-9a-f]{40}$ ]]; then
    echo 'Expected a Git commit SHA followed by the frontend archive.' >&2
    exit 1
fi

as_app() {
    runuser -u golddash -- "$@"
}

schema_revision() {
    as_app psql -X -d golddash -Atqc 'SELECT version_num FROM alembic_version ORDER BY version_num'
}

wait_for_api() {
    curl -fsS --retry 12 --retry-connrefused --retry-delay 1 --max-time 5 \
        http://127.0.0.1:8000/ready || return
    printf '\n'
}

cd "$app_dir"
if [[ ! -r .env || ! -x "$uv" || ! -d "$web_dir" ]]; then
    echo 'The existing GoldDash installation is missing its .env, uv or frontend.' >&2
    exit 1
fi
if ! as_app git diff --quiet HEAD --; then
    echo 'The deployed checkout has tracked changes. Review them before deploying.' >&2
    exit 1
fi
previous_commit=$(as_app git rev-parse HEAD)
previous_schema=$(schema_revision)
stage=$(mktemp -d /srv/golddash/.release.XXXXXXXX)
backend_started=false

cleanup() {
    local status=$?
    if [[ ! -e "$web_dir" && -d "$stage/previous-web" ]]; then
        if ! mv -T -- "$stage/previous-web" "$web_dir"; then
            echo "Could not restore the frontend. The previous files are at $stage/previous-web." >&2
            status=1
        fi
    fi
    if (( status != 0 )) && [[ "$backend_started" == true && -d "$stage/web" ]]; then
        local current_schema
        if current_schema=$(schema_revision) && [[ "$current_schema" == "$previous_schema" ]]; then
            echo "Release failed. Restoring backend commit $previous_commit." >&2
            if ! { systemctl stop golddash && as_app git checkout --detach "$previous_commit" &&
                as_app "$uv" sync --locked --no-dev --python 3.12 &&
                systemctl start golddash && wait_for_api; }; then
                echo 'Backend recovery failed. Inspect journalctl -u golddash.' >&2
            fi
        else
            echo 'The database revision changed or could not be checked. Inspect the migration and service logs before recovering.' >&2
        fi
    fi
    if [[ -e "$web_dir" || ! -d "$stage/previous-web" ]]; then
        rm -rf -- "$stage"
    fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

# Only the unprivileged deployment account extracts the incoming build.
chmod 0711 "$stage"
install -d -o golddash-deploy -g golddash-deploy -m 0755 "$stage/web"
runuser -u golddash-deploy -- tar -xzf - -C "$stage/web" --no-same-owner --no-same-permissions
if [[ ! -s "$stage/web/index.html" || ! -d "$stage/web/assets" ||
      -n "$(find "$stage/web" ! -type d ! -type f -print -quit)" ]]; then
    echo 'The frontend archive does not contain a valid build.' >&2
    exit 1
fi
chmod -R a=rX,u+w -- "$stage/web"

as_app git fetch --no-tags "$repo" refs/heads/test
if [[ "$(as_app git rev-parse FETCH_HEAD)" != "$revision" ]]; then
    echo 'The test branch moved since CI started. Run the workflow for its current head.' >&2
    exit 1
fi

backend_started=true
systemctl stop golddash
as_app git checkout --detach "$revision"
as_app "$uv" sync --locked --no-dev --python 3.12
as_app .venv/bin/alembic upgrade head
systemctl start golddash
wait_for_api

mv -T -- "$web_dir" "$stage/previous-web"
mv -T -- "$stage/web" "$web_dir"
printf 'Deployed GoldDash commit %s\n' "$revision"
