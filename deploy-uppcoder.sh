#!/usr/bin/env bash
# Update and restart a ReelDrop instance in the existing Uppcoder Python workspace.
set -Eeuo pipefail
umask 077

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
SCRIPT="$ROOT/deploy-uppcoder.sh"
CONFIG_DIR="$HOME/.config/reeldrop"
CONFIG_FILE="$CONFIG_DIR/uppcoder.env"
KEY_FILE="$CONFIG_DIR/access-key"
LOG_FILE="$CONFIG_DIR/server.log"
cd -- "$ROOT"

fail() { printf 'ReelDrop: %s\n' "$*" >&2; exit 1; }
usage() {
    cat <<'EOF'
One-time setup (uses your existing private access-key file):
  bash deploy-uppcoder.sh --configure BACKEND_HOST FRONTEND_ORIGIN [APPROVED_PLATFORMS] [APPROVED_CUSTOM_HOSTS]

Future deployments:
  bash deploy-uppcoder.sh                 # git pull, restart, health check
  bash deploy-uppcoder.sh --restart-only  # restart current checkout, no git pull

Only enable external source profiles for authorized media and permitted workloads.
APPROVED_PLATFORMS may be a comma-separated list, or 'all' for every curated
profile provided by the installed version. Arbitrary websites remain blocked.
EOF
}

mode="${1:---deploy}"
case "$mode" in
    --help|-h) usage; exit 0 ;;
    --configure)
        [[ $# -ge 3 && $# -le 5 ]] || { usage; exit 1; }
        [[ "$2" =~ ^[a-z0-9.-]+\.[a-z0-9.-]+$ ]] || fail 'Provide the backend hostname only (no https:// or /app).'
        [[ "$3" =~ ^https://[a-z0-9.-]+\.[a-z0-9.-]+$ ]] || fail 'Provide the exact HTTPS frontend origin (no trailing slash).'
        [[ -s "$KEY_FILE" ]] || fail 'Existing private access-key file not found. Do not put the key in Git.'
        mkdir -p -- "$CONFIG_DIR"
        chmod 700 "$CONFIG_DIR"
        temp_file="$(mktemp "$CONFIG_DIR/uppcoder.env.XXXXXX")"
        {
            printf 'REELDROP_PUBLIC_HOST=%q\n' "$2"
            printf 'REELDROP_FRONTEND_ORIGIN=%q\n' "$3"
            printf 'REELDROP_ENABLED_PLATFORMS=%q\n' "${4:-}"
            printf 'REELDROP_ALLOWED_HOSTS=%q\n' "${5:-}"
        } > "$temp_file"
        chmod 600 "$temp_file"
        mv -f -- "$temp_file" "$CONFIG_FILE"
        printf 'Saved deployment configuration outside the repository.\n'
        exec bash "$SCRIPT" --deploy
        ;;
    --deploy)
        [[ $# -le 1 ]] || { usage; exit 1; }
        [[ -s "$CONFIG_FILE" && -s "$KEY_FILE" ]] || fail 'Run --configure once before deploying.'
        git pull --ff-only
        # Re-execute after pull in case the deployment script was updated too.
        exec bash "$SCRIPT" --restart-only
        ;;
    --restart-only) [[ $# -eq 1 ]] || { usage; exit 1; } ;;
    *) usage; exit 1 ;;
esac

[[ -s "$CONFIG_FILE" && -s "$KEY_FILE" ]] || fail 'Missing private deployment configuration or access key.'
for command in pixi curl pgrep readlink nohup; do
    command -v "$command" >/dev/null || fail "Required command is missing: $command"
done

# This file is created by --configure and kept private to this account.
set -a
source "$CONFIG_FILE"
set +a
export REELDROP_CLOUD=1
export PORT=8000
export REELDROP_ACCESS_KEY="$(cat -- "$KEY_FILE")"
export REELDROP_MEDIA_TOOLS="$CONFIG_DIR/media"
export REELDROP_SESSION_DB="$CONFIG_DIR/sessions.sqlite3"

# Check the new version before stopping the currently running server.
pixi run -e python-dev python -B -c 'import app, shutil, yt_dlp; app.verify_cloud_config(); assert shutil.which("ffmpeg") and shutil.which("ffprobe"), "Missing FFmpeg tools"; print("Backend configuration valid"); print(app.youtube_runtime_report()) if "youtube" in app.CLOUD_PLATFORMS else None'

mkdir -p -- "$REELDROP_MEDIA_TOOLS"
cp -- cloud_media_tool.py "$REELDROP_MEDIA_TOOLS/ffmpeg"
cp -- cloud_media_tool.py "$REELDROP_MEDIA_TOOLS/ffprobe"
chmod 700 "$REELDROP_MEDIA_TOOLS/ffmpeg" "$REELDROP_MEDIA_TOOLS/ffprobe"

server_pids() {
    local pid cwd
    while IFS= read -r pid; do
        [[ -n "$pid" ]] || continue
        cwd="$(readlink -f "/proc/$pid/cwd" 2>/dev/null || true)"
        [[ "$cwd" == "$ROOT" ]] && printf '%s\n' "$pid"
    done < <(pgrep -u "$(id -u)" -f '^(.*/)?python(3(\.[0-9]+)?)? -u app\.py$' || true)
}

# Limit termination to ReelDrop processes belonging to this checkout and user.
mapfile -t old_pids < <(server_pids)
for pid in "${old_pids[@]}"; do
    kill -TERM "$pid" 2>/dev/null || true
done
for _ in {1..10}; do
    [[ -z "$(server_pids)" ]] && break
    sleep 1
done
[[ -z "$(server_pids)" ]] || fail 'Previous ReelDrop process is still running; inspect it before trying again.'

nohup pixi run -e python-dev python -u app.py > "$LOG_FILE" 2>&1 < /dev/null &
launcher_pid=$!
printf 'ReelDrop started; waiting for health check...\n'
for _ in {1..15}; do
    if ! kill -0 "$launcher_pid" 2>/dev/null; then
        fail "Backend exited. Check $LOG_FILE"
    fi
    if [[ "$(curl -fsS --max-time 2 http://127.0.0.1:8000/health 2>/dev/null || true)" == 'OK' ]] && [[ -n "$(server_pids)" ]]; then
        printf 'OK â€” ReelDrop backend is running. Frontend: %s\n' "$REELDROP_FRONTEND_ORIGIN"
        exit 0
    fi
    sleep 1
done
fail "Health check timed out. Check $LOG_FILE"
