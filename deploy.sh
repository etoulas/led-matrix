#!/usr/bin/env bash
# deploy.sh: sync src/ to the Pi and control the LED app there.
# The Mac repo is the source of truth; nothing is edited on the Pi.
#
#   ./deploy.sh [run] [main.py args...]  sync, stop, start in dev mode (nohup), show log head
#   ./deploy.sh sync                     rsync src/ -> Pi only
#   ./deploy.sh stop                     stop dev process and/or service, panel goes dark
#   ./deploy.sh logs [N]                 last N log lines (journal if service active, else run.log)
#   ./deploy.sh status                   process, service, sound module, throttling, load
#   ./deploy.sh bootstrap                one-time: copy prebuilt rgbmatrix bindings + fonts into vendor/
#   ./deploy.sh service-install          install/enable systemd unit (args in /etc/default/led-app)
#   ./deploy.sh service-restart          sync + systemctl restart
#   ./deploy.sh service-disable          stop now and don't start on boot (unit stays installed)
#   ./deploy.sh service-enable           start on boot again, and start now
#   ./deploy.sh service-remove           disable and remove the unit
#
# Env overrides: LED_HOST (default retropie), LED_REMOTE_DIR, LED_MATRIX_SRC.
set -euo pipefail

HOST="${LED_HOST:-retropie}"
REMOTE_DIR="${LED_REMOTE_DIR:-/home/pi/led-app}"
# rgb-nobusy: a copy of ~/projects/rpi-rgb-led-matrix built with -DDISABLE_BUSY_WAITING (2026-12-09).
# The original clone still holds the older busy-waiting build: LED_MATRIX_SRC=... bootstrap to go back.
MATRIX_SRC="${LED_MATRIX_SRC:-/home/pi/projects/rgb-nobusy}"
SERVICE="led-app"
ROOT="$(cd "$(dirname "$0")" && pwd)"
# Regex that matches the app process but not the remote shell running this
# script's own command line (the [m] trick), so pgrep/pkill don't hit themselves.
PROC_RE="${REMOTE_DIR}/[m]ain[.]py"

remote() { ssh -o BatchMode=yes -o ConnectTimeout=15 "$HOST" "$@"; }

cmd_sync() {
  # vendor/ (bindings, fonts) and run.log live only on the Pi: excluded paths
  # are also protected from --delete.
  rsync -az --delete \
    --exclude '__pycache__/' --exclude '*.pyc' \
    --exclude '/vendor/' --exclude '/run.log' \
    "$ROOT/src/" "$HOST:$REMOTE_DIR/"
  echo "synced src/ -> $HOST:$REMOTE_DIR"
}

cmd_stop() {
  remote "
    if systemctl is-active --quiet $SERVICE 2>/dev/null; then
      sudo systemctl stop $SERVICE && echo 'service stopped'
    fi
    if pgrep -f '$PROC_RE' >/dev/null; then
      sudo pkill -TERM -f '$PROC_RE'
      for _ in \$(seq 1 20); do pgrep -f '$PROC_RE' >/dev/null || { echo 'dev process stopped'; exit 0; }; sleep 0.5; done
      echo 'still running after 10s, sending SIGKILL'; sudo pkill -KILL -f '$PROC_RE'
    fi
    true"
}

cmd_run() {
  cmd_sync
  cmd_stop
  local args=""
  [ $# -gt 0 ] && args="$(printf '%q ' "$@")"
  # -u: unbuffered log; -B: no root-owned __pycache__ in pi's tree (would break rsync --delete).
  # cd must NOT be chained with && before the '&': that backgrounds a subshell which keeps
  # ssh's stdout open, and ssh would then never return.
  remote "cd $REMOTE_DIR || exit 1
    sudo nohup python3 -u -B $REMOTE_DIR/main.py $args > run.log 2>&1 < /dev/null &
    sleep 6; echo '--- run.log'; tail -n 20 $REMOTE_DIR/run.log
    pgrep -f '$PROC_RE' >/dev/null && echo '--- running' || { echo '--- NOT running'; exit 1; }"
}

cmd_logs() {
  local n="${1:-50}"
  remote "if systemctl is-active --quiet $SERVICE 2>/dev/null; then
      sudo journalctl -u $SERVICE -n $n --no-pager
    else
      tail -n $n $REMOTE_DIR/run.log
    fi"
}

cmd_status() {
  remote "
    echo -n 'app process: '; pgrep -af '$PROC_RE' || echo none
    echo -n 'service:     '; systemctl is-active $SERVICE 2>/dev/null || true
    echo -n 'snd_bcm2835: '; grep -q '^snd_bcm2835 ' /proc/modules && echo LOADED || echo 'not loaded'
    echo -n 'throttled:   '; (vcgencmd get_throttled 2>/dev/null || /opt/vc/bin/vcgencmd get_throttled 2>/dev/null || echo n/a)
    echo -n 'temp:        '; (vcgencmd measure_temp 2>/dev/null || /opt/vc/bin/vcgencmd measure_temp 2>/dev/null || echo n/a)
    echo -n 'load:        '; cat /proc/loadavg
    echo -n 'mem:         '; free -m | awk '/^Mem/ {print \$3\" MB used / \"\$2\" MB\"}'
    echo -n 'python:      '; python3 --version"
}

cmd_bootstrap() {
  # Copies the ALREADY BUILT bindings; never rebuilds them (takes ages on a Pi 1).
  remote "set -e
    src=$MATRIX_SRC/bindings/python/rgbmatrix
    mkdir -p $REMOTE_DIR/vendor/fonts
    if ls \$src/core*.so >/dev/null 2>&1; then
      rm -rf $REMOTE_DIR/vendor/rgbmatrix
      cp -r \$src $REMOTE_DIR/vendor/rgbmatrix
      rm -rf $REMOTE_DIR/vendor/rgbmatrix/__pycache__
      echo \"copied bindings from \$src\"
    else
      echo \"no built bindings (core*.so) in \$src: will rely on a system-wide install\"
    fi
    cp $MATRIX_SRC/fonts/*.bdf $REMOTE_DIR/vendor/fonts/ && echo 'copied BDF fonts'
    cd $REMOTE_DIR && sudo python3 -B -c 'import sys; sys.path.insert(0, \"vendor\"); import rgbmatrix, rgbmatrix.graphics; print(\"rgbmatrix import OK:\", rgbmatrix.__file__)'"
}

cmd_service_install() {
  remote "sudo tee /etc/systemd/system/$SERVICE.service >/dev/null" < "$ROOT/systemd/$SERVICE.service"
  remote "set -e
    [ -f /etc/default/$SERVICE ] || echo 'LED_ARGS=--plugin hello' | sudo tee /etc/default/$SERVICE >/dev/null
    sudo systemctl daemon-reload
    sudo systemctl enable $SERVICE
    echo \"installed; args: \$(cat /etc/default/$SERVICE)\""
}

cmd_service_restart() {
  cmd_sync
  # A dev-mode process would fight the service for the GPIO pins.
  remote "sudo pkill -TERM -f '$PROC_RE' || true; sudo systemctl restart $SERVICE; sleep 6; systemctl --no-pager status $SERVICE | head -n 15"
}

cmd_service_disable() {
  remote "sudo systemctl disable --now $SERVICE && echo \"$SERVICE: \$(systemctl is-enabled $SERVICE 2>/dev/null), \$(systemctl is-active $SERVICE 2>/dev/null)\""
}

cmd_service_enable() {
  remote "sudo systemctl enable --now $SERVICE && echo \"$SERVICE: \$(systemctl is-enabled $SERVICE 2>/dev/null), \$(systemctl is-active $SERVICE 2>/dev/null)\""
}

cmd_service_remove() {
  remote "sudo systemctl disable --now $SERVICE 2>/dev/null || true
    sudo rm -f /etc/systemd/system/$SERVICE.service && sudo systemctl daemon-reload && echo removed"
}

cmd="${1:-run}"
[ $# -gt 0 ] && shift
case "$cmd" in
  run) cmd_run "$@" ;;
  sync) cmd_sync ;;
  stop) cmd_stop ;;
  logs) cmd_logs "$@" ;;
  status) cmd_status ;;
  bootstrap) cmd_bootstrap ;;
  service-install) cmd_service_install ;;
  service-restart) cmd_service_restart ;;
  service-disable) cmd_service_disable ;;
  service-enable) cmd_service_enable ;;
  service-remove) cmd_service_remove ;;
  -h|--help|help) sed -n '2,18p' "$0" ;;
  -*) cmd_run "$cmd" "$@" ;;  # './deploy.sh --plugin hello' == './deploy.sh run --plugin hello'
  *) echo "unknown command: $cmd (try --help)" >&2; exit 2 ;;
esac
