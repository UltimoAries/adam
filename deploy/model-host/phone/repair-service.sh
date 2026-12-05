#!/data/data/com.termux/files/usr/bin/bash
# Repair the existing, single-server Termux adam-ollama service.
# Keep its bind address, models, boot setup, and log rotation unchanged.
set -euo pipefail
service="$PREFIX/var/service/adam-ollama"
test -f "$HOME/adam-phone/server.env"
test -f "$HOME/adam-phone/warm-model.sh"
test -f "$service/run"
command -v chpst >/dev/null
command -v pkill >/dev/null
export SVDIR="$PREFIX/var/service"
backup="$HOME/adam-phone/service-backup-$(date +%Y%m%dT%H%M%S)"
mkdir -m 700 "$backup"
cp "$service/run" "$backup/run"
if test -f "$service/finish"; then cp "$service/finish" "$backup/finish"; fi
sv down adam-ollama
# This service owns the phone's one Ollama listener. Clean up runners orphaned
# by earlier versions before starting a new model copy.
pkill -TERM -f "^$PREFIX/lib/ollama/llama-server --model " || true
pkill -TERM -f "^bash $HOME/adam-phone/warm-model.sh" || true
cat > "$service/run" <<'RUN'
#!/data/data/com.termux/files/usr/bin/bash
exec 2>&1
cd "$HOME"
. "$HOME/adam-phone/server.env"
export OLLAMA_HOST="$ADAM_BIND_ADDRESS:11434"
export OLLAMA_NO_CLOUD=1 OLLAMA_KEEP_ALIVE=-1
export OLLAMA_MAX_LOADED_MODELS=1 OLLAMA_NUM_PARALLEL=1
export OLLAMA_CONTEXT_LENGTH=4096
# Bound restart churn while Wi-Fi is reconnecting and the bind address is absent.
sleep 2
# Give warmup its own process group so finish also stops its active curl child.
chpst -P bash "$HOME/adam-phone/warm-model.sh" &
printf '%s\n' "$!" > "$HOME/adam-phone/warmup.pid"
unset LD_PRELOAD
exec /system/bin/env "$PREFIX/bin/ollama" serve
RUN
cat > "$service/finish" <<'FINISH'
#!/data/data/com.termux/files/usr/bin/bash
# runsv invokes finish after serve exits, before starting its replacement.
pid_file="$HOME/adam-phone/warmup.pid"
warm_pid=$(cat "$pid_file" 2>/dev/null || true)
case "$warm_pid" in
    ''|*[!0-9]*) ;;
    *)
        command_line=$(tr '\0' ' ' < "/proc/$warm_pid/cmdline" 2>/dev/null || true)
        case "$command_line" in
            *"$HOME/adam-phone/warm-model.sh"*) kill -TERM -- "-$warm_pid" 2>/dev/null || true ;;
        esac
        ;;
esac
rm -f "$pid_file"
pkill -TERM -f "^$PREFIX/lib/ollama/llama-server --model " || true
exit 0
FINISH
chmod 700 "$service/run" "$service/finish"
termux-wake-lock
sv up adam-ollama
sv status adam-ollama
printf 'Previous service scripts saved in %s\n' "$backup"
