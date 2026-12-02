#!/usr/bin/env bash
# Test inside a distribution container. Run as root.
#   distro-test.sh <name> [--gui] [--connect]
set -u

NAME="${1:-unknown}"
shift || true
WANT_GUI=0
WANT_CONNECT=0
for arg in "$@"; do
  [[ "$arg" == "--gui" ]] && WANT_GUI=1
  [[ "$arg" == "--connect" ]] && WANT_CONNECT=1
done

OUT="/out"
mkdir -p "$OUT"
PASS=0
FAIL=0
ok()   { echo "  [OK]   $*"; PASS=$((PASS+1)); }
bad()  { echo "  [FAIL] $*"; FAIL=$((FAIL+1)); }

# Test server parameters (generic defaults).
SRV_NAME="${SRV_NAME:-my-server}"
SRV_HOST="${SRV_HOST:-192.168.1.10}"
SRV_BUSID="${SRV_BUSID:-1-1.2.1}"
SRV_DEVICE="${SRV_DEVICE:-Demo Device}"

echo "================================================================"
echo " Distribution: $NAME"
echo "================================================================"
( . /etc/os-release 2>/dev/null && echo "  $PRETTY_NAME" ) || true
echo "  python3 : $(python3 --version 2>&1)"
echo "  usbip   : $(usbip version 2>&1 | head -1)"
echo

cd /src
export PYTHONPATH=/src
export XDG_CONFIG_HOME=/tmp/cfg

# --- 1. unit tests ----------------------------------------------------------
if python3 -m unittest discover -s tests -q >/tmp/unit.log 2>&1; then
  ok "unit tests"
else
  bad "unit tests"; cat /tmp/unit.log
fi

# --- 2. CLI -----------------------------------------------------------------
if python3 -m usbipmgr add "$SRV_NAME" "$SRV_HOST" --busid "$SRV_BUSID" >/dev/null 2>&1; then
  ok "usbipmgr add"
else
  bad "usbipmgr add"
fi

if python3 -m usbipmgr list | grep -q "$SRV_HOST"; then
  ok "usbipmgr list"
else
  bad "usbipmgr list"
fi

if python3 -m usbipmgr devices "$SRV_NAME" | grep -q "$SRV_DEVICE"; then
  ok "usbipmgr devices (sees $SRV_DEVICE)"
else
  bad "usbipmgr devices"
  python3 -m usbipmgr devices "$SRV_NAME" 2>&1 | sed 's/^/         /'
fi

if python3 -m usbipmgr check | grep -q "$SRV_NAME: online"; then
  ok "usbipmgr check (online)"
else
  bad "usbipmgr check"
fi

# --- 3. optional: a real attach ---------------------------------------------
if [[ "$WANT_CONNECT" == "1" ]]; then
  if python3 -m usbipmgr connect "$SRV_NAME" 2>&1 | tee /tmp/connect.log | grep -q "port"; then
    ok "usbipmgr connect -> $(grep -o 'port [0-9?]*' /tmp/connect.log | head -1)"
    python3 -m usbipmgr ports | sed 's/^/         /'
    python3 -m usbipmgr disconnect "$SRV_NAME" >/dev/null 2>&1 && ok "usbipmgr disconnect"
  else
    bad "usbipmgr connect"; cat /tmp/connect.log
  fi
fi

# --- 4. GUI (smoke test + screenshot) ---------------------------------------
if [[ "$WANT_GUI" == "1" ]]; then
  if ! python3 -c "import gi; gi.require_version('Gtk','4.0')" 2>/dev/null; then
    bad "no PyGObject/GTK4 - skipping GUI"
  else
    Xvfb :99 -screen 0 1100x720x24 >/tmp/xvfb.log 2>&1 &
    XPID=$!
    sleep 2
    DISPLAY=:99 GDK_BACKEND=x11 NO_AT_BRIDGE=1 python3 -m usbipmgr gui >/tmp/gui.log 2>&1 &
    GPID=$!
    sleep 7
    if kill -0 "$GPID" 2>/dev/null; then
      ok "GUI started and running (PID $GPID)"
      if command -v import >/dev/null 2>&1; then
        DISPLAY=:99 import -window root "$OUT/gui-$NAME.png" 2>/dev/null \
          && ok "screenshot: gui-$NAME.png"
      fi
    else
      bad "GUI exited early"; cat /tmp/gui.log
    fi
    kill "$GPID" 2>/dev/null || true
    kill "$XPID" 2>/dev/null || true
  fi
fi

echo
echo "  RESULT: $PASS ok, $FAIL fail"
[[ "$FAIL" == "0" ]]
