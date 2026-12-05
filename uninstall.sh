#!/usr/bin/env bash
#
# Uninstalls USBIP Manager (usbipmgr).
#
#   ./uninstall.sh                 # remove the program, keep your saved servers
#   ./uninstall.sh --purge         # remove EVERYTHING: program, config, caches,
#                                  #   state, logs and the module-autoload file
#   ./uninstall.sh --keep-config   # same as the default (kept for clarity)
#
set -uo pipefail

PKG="usbipmgr"
PURGE=0
for arg in "$@"; do
  case "$arg" in
    --purge) PURGE=1 ;;
    --keep-config) : ;;   # default behaviour
    -h|--help) sed -n '3,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) printf 'unknown option: %s\n' "$arg" >&2; exit 2 ;;
  esac
done

# Colors (only when stdout is a terminal).
if [ -t 1 ]; then
  C_RESET=$'\033[0m'; C_BOLD=$'\033[1m'
  C_BLUE=$'\033[1;34m'; C_GREEN=$'\033[1;32m'; C_CYAN=$'\033[1;36m'
  C_YELLOW=$'\033[1;33m'; C_RED=$'\033[1;31m'
else
  C_RESET=""; C_BOLD=""; C_BLUE=""; C_GREEN=""; C_CYAN=""; C_YELLOW=""; C_RED=""
fi

log()  { printf '%s==>%s %s\n' "$C_BLUE" "$C_RESET" "$*"; }
warn() { printf '%s[!]%s %s\n' "$C_YELLOW" "$C_RESET" "$*" >&2; }

if [ "$(id -u)" = 0 ]; then SUDO=""; else SUDO="sudo"; fi

# Home directory of the user who ran the script (even through sudo).
if [ -n "${SUDO_USER:-}" ] && [ "${SUDO_USER}" != root ]; then
  if command -v getent >/dev/null 2>&1; then
    USER_HOME="$(getent passwd "${SUDO_USER}" | cut -d: -f6)"
  elif command -v dscl >/dev/null 2>&1; then
    USER_HOME="$(dscl . -read "/Users/${SUDO_USER}" NFSHomeDirectory 2>/dev/null | awk '{print $2}')"
  else
    USER_HOME="$(eval echo "~${SUDO_USER}")"
  fi
else
  USER_HOME="${HOME}"
fi

# XDG locations (fall back to the standard ones under the user's home).
CONFIG_HOME="${XDG_CONFIG_HOME:-$USER_HOME/.config}"
CACHE_HOME="${XDG_CACHE_HOME:-$USER_HOME/.cache}"
DATA_HOME="${XDG_DATA_HOME:-$USER_HOME/.local/share}"
STATE_HOME="${XDG_STATE_HOME:-$USER_HOME/.local/state}"

detect_distro() {
  local id="" like=""
  if [ "$(uname -s)" = "Darwin" ]; then echo macos; return; fi
  if [ -r /etc/os-release ]; then . /etc/os-release; id="${ID:-}"; like="${ID_LIKE:-}"; fi
  case " ${id} ${like} " in
    *" nixos "*) echo nixos; return ;;
    *" arch "*|*" manjaro "*|*" endeavouros "*) echo arch; return ;;
    *" fedora "*|*" rhel "*|*" centos "*) echo fedora; return ;;
    *" debian "*|*" ubuntu "*|*" mint "*|*" zorin "*|*" pop "*) echo debian; return ;;
  esac
  if [ -e /etc/NIXOS ] || { [ ! -e /etc/os-release ] && [ -d /nix/store ]; }; then
    echo nixos; return
  fi
  echo unknown
}
DISTRO="$(detect_distro)"
log "Detected distribution: ${DISTRO}"

# --- 1. distribution package ------------------------------------------------
remove_nixos() {
  local NIX=(nix --extra-experimental-features nix-command --extra-experimental-features flakes)
  local name="" line
  while IFS= read -r line; do
    case "$line" in
      Name:*)
        name="${line#Name:}"
        name="${name#"${name%%[![:space:]]*}"}"   # strip leading spaces
        ;;
      *usbipmgr-*)
        if [ -n "$name" ]; then
          "${NIX[@]}" profile remove "$name" >/dev/null 2>&1
          return 0
        fi
        ;;
    esac
  done < <("${NIX[@]}" profile list 2>/dev/null)
  "${NIX[@]}" profile remove "$PKG" >/dev/null 2>&1 \
    || "${NIX[@]}" profile remove default >/dev/null 2>&1 || true
}

if [ "$PURGE" = 1 ]; then
  log "Purging the distribution package (if installed)"
else
  log "Removing the distribution package (if installed)"
fi
case "$DISTRO" in
  debian)
    if [ "$PURGE" = 1 ]; then
      $SUDO apt-get purge -y "$PKG" >/dev/null 2>&1 || $SUDO dpkg -P "$PKG" >/dev/null 2>&1 || true
    else
      $SUDO apt-get remove -y "$PKG" >/dev/null 2>&1 || $SUDO dpkg -r "$PKG" >/dev/null 2>&1 || true
    fi
    ;;
  fedora)
    $SUDO dnf remove -y "$PKG" >/dev/null 2>&1 || $SUDO rpm -e "$PKG" >/dev/null 2>&1 || true
    ;;
  arch)
    if [ "$PURGE" = 1 ]; then
      $SUDO pacman -Rns --noconfirm "$PKG" >/dev/null 2>&1 || true
    else
      $SUDO pacman -R --noconfirm "$PKG" >/dev/null 2>&1 || true
    fi
    ;;
  nixos)
    remove_nixos
    ;;
esac

# --- 2. fallback install ----------------------------------------------------
remove_fallback() {
  local prefix="$1"
  rm -rf "$prefix/lib/$PKG"
  rm -f "$prefix/bin/$PKG" "$prefix/bin/$PKG-gui"
  rm -f "$prefix/share/applications/$PKG.desktop"
  rm -f "$prefix/share/icons/hicolor/scalable/apps/$PKG.svg"
  rm -f "$prefix/share/icons/hicolor/scalable/apps/$PKG-symbolic.svg"
}
log "Removing fallback install files"
remove_fallback "$USER_HOME/.local"
rm -rf "$USER_HOME/Applications/USBIP Manager.app"
# macOS: stop running usbip-macos attachments and clear their state
if [ "$DISTRO" = "macos" ]; then
  if pgrep -f "usbip-macos.*attach" >/dev/null 2>&1 || [ -d "/var/run/$PKG" ]; then
    $SUDO pkill -TERM -f "usbip-macos.*attach" >/dev/null 2>&1 || true
    $SUDO rm -rf "/var/run/$PKG"
  fi
fi
# macOS: remove the Lima VM created by the installer
if [ "$DISTRO" = "macos" ] && command -v limactl >/dev/null 2>&1; then
  if limactl list --quiet 2>/dev/null | grep -qx "$PKG"; then
    log "Removing the Lima VM '$PKG'"
    limactl stop "$PKG" >/dev/null 2>&1 || true
    limactl delete --force "$PKG" >/dev/null 2>&1 || true
  fi
fi
# macOS: remove the app icons synced from the VM
if [ "$DISTRO" = "macos" ]; then
  for app in "$USER_HOME"/Applications/*.app; do
    [ -d "$app" ] || continue
    if [ -f "$app/Contents/Resources/usbipmgr-vm-app" ]; then
      rm -rf "$app"
    fi
  done
fi
# macOS: remove the hourly app-icon refresh job (launchd)
if [ "$DISTRO" = "macos" ]; then
  agent="$USER_HOME/Library/LaunchAgents/io.github.usbipmgr.apps-sync.plist"
  if [ -f "$agent" ]; then
    target_uid="$(id -u)"
    if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ] && [ "${SUDO_USER}" != root ]; then
      target_uid="$(id -u "$SUDO_USER" 2>/dev/null || echo 0)"
    fi
    launchctl bootout "gui/$target_uid/io.github.usbipmgr.apps-sync" >/dev/null 2>&1 \
      || launchctl unload "$agent" >/dev/null 2>&1 || true
    rm -f "$agent"
    log "Removed the hourly app-icon refresh job"
  fi
fi
if [ -e "/usr/local/lib/$PKG" ] || [ -e "/usr/local/bin/$PKG" ] || [ -e "/usr/local/bin/$PKG-gui" ]; then
  $SUDO rm -rf "/usr/local/lib/$PKG"
  $SUDO rm -f "/usr/local/bin/$PKG" "/usr/local/bin/$PKG-gui" \
    "/usr/local/share/applications/$PKG.desktop" \
    "/usr/local/share/icons/hicolor/scalable/apps/$PKG.svg" \
    "/usr/local/share/icons/hicolor/scalable/apps/$PKG-symbolic.svg"
fi

# --- 3. saved data ----------------------------------------------------------
if [ "$PURGE" = 1 ]; then
  log "Purging all saved data (config, cache, state, logs)"
  rm -rf "$CONFIG_HOME/$PKG" "$CACHE_HOME/$PKG" "$DATA_HOME/$PKG" "$STATE_HOME/$PKG"
  rm -f /tmp/"$PKG"*.log /tmp/"$PKG"*.pid
  [ -e "/etc/modules-load.d/$PKG.conf" ] && $SUDO rm -f "/etc/modules-load.d/$PKG.conf"
  if [ -e "/etc/udev/rules.d/60-$PKG.rules" ]; then
    $SUDO rm -f "/etc/udev/rules.d/60-$PKG.rules"
    $SUDO udevadm control --reload-rules >/dev/null 2>&1 || true
  fi
  log "  removed: $CONFIG_HOME/$PKG, $CACHE_HOME/$PKG, $DATA_HOME/$PKG, $STATE_HOME/$PKG, /etc/modules-load.d/$PKG.conf"
else
  log "Keeping your saved servers: $CONFIG_HOME/$PKG (use --purge to remove everything)"
fi

# --- 4. refresh the menu/icon cache -----------------------------------------
command -v update-desktop-database >/dev/null && update-desktop-database "$USER_HOME/.local/share/applications" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t -f "$USER_HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true

printf '\n%s==>%s %s%sDone - USBIP Manager removed.%s\n' \
  "$C_BLUE" "$C_RESET" "$C_GREEN" "$C_BOLD" "$C_RESET"
if [ "$DISTRO" = "macos" ]; then
  warn "Homebrew/MacPorts packages (python, gtk4, pygobject3, rust, lima) are left in place."
else
  warn "System dependencies (usbip, gtk4, python3-gi) and the vhci-hcd module are left in place."
fi
