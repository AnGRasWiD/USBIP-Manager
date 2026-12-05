#!/usr/bin/env bash
#
# usbipmgr installer.
#
# By default (auto): detect the distribution, install the required dependencies,
# build the native package (deb / rpm / pkg.tar.zst / nix) and install it.
# On macOS it installs into ~/.local (Homebrew provides the GUI dependencies).
#
#   ./install.sh                    # auto: deps + package + install
#   ./install.sh --uninstall        # remove the installed package
#   ./install.sh --fallback         # no package: copy files into ~/.local
#   ./install.sh --fallback --prefix /usr/local
#   sudo ./install.sh               # also works (build is dropped to the user)
#
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PKG="usbipmgr"
VERSION="1.0.0"
WORK=""
MODE="auto"
PREFIX=""
UNINSTALL=0
GUI_INSTALLED=1

# Colors (only when stdout is a terminal).
if [ -t 1 ]; then
  C_RESET=$'\033[0m'; C_BOLD=$'\033[1m'; C_DIM=$'\033[2m'
  C_BLUE=$'\033[1;34m'; C_GREEN=$'\033[1;32m'; C_CYAN=$'\033[1;36m'
  C_YELLOW=$'\033[1;33m'; C_RED=$'\033[1;31m'; C_MAGENTA=$'\033[1;35m'
else
  C_RESET=""; C_BOLD=""; C_DIM=""; C_BLUE=""; C_GREEN=""; C_CYAN=""; C_YELLOW=""; C_RED=""; C_MAGENTA=""
fi

# Progress bar + spinner (used while installing dependencies).
_SPIN='|/-\'
_bar() {
  local done="${1:-0}" total="${2:-0}" label="${3:-}" width=24 filled i filled_s="" empty_s=""
  [ "$total" -gt 0 ] || total=1
  filled=$(( done * width / total )); [ "$filled" -gt "$width" ] && filled="$width"
  i=0
  while [ "$i" -lt "$width" ]; do
    if [ "$i" -lt "$filled" ]; then filled_s="${filled_s}#"; else empty_s="${empty_s}-"; fi
    i=$((i + 1))
  done
  printf '\r\033[K    [%s%s%s%s%s] %s/%s  %s' \
    "$C_GREEN" "$filled_s" "$C_DIM" "$empty_s" "$C_RESET" "$done" "$total" "$label"
}

log()  { printf '%s==>%s %s\n' "$C_BLUE" "$C_RESET" "$*"; }
warn() { printf '%s[!]%s %s\n' "$C_YELLOW" "$C_RESET" "$*" >&2; }
die()  { printf '%s[x]%s %s\n' "$C_RED" "$C_RESET" "$*" >&2; exit 1; }

cleanup() { if [ -n "$WORK" ]; then rm -rf "$WORK"; fi; }
trap cleanup EXIT

# If run through sudo, drop back to the regular user - some tools (e.g. makepkg
# on Arch) refuse to run as root.
if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ] && [ "${SUDO_USER}" != root ]; then
  log "Detected a sudo run - continuing as ${SUDO_USER}"
  exec sudo -u "${SUDO_USER}" -H -- "$0" "$@"
fi
if [ "$(id -u)" = 0 ]; then SUDO=""; else SUDO="sudo"; fi

while [ $# -gt 0 ]; do
  case "$1" in
    --uninstall) UNINSTALL=1 ;;
    --fallback)  MODE="fallback" ;;
    --user)      MODE="fallback"; PREFIX="$HOME/.local" ;;
    --system)    MODE="fallback"; PREFIX="/usr/local" ;;
    --prefix)    MODE="fallback"; PREFIX="${2:?missing value for --prefix}"; shift ;;
    -h|--help)   sed -n '3,14p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    *) die "unknown option: $1" ;;
  esac
  shift
done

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
  # No recognized /etc/os-release: recognize NixOS by its traces.
  if [ -e /etc/NIXOS ] || { [ ! -e /etc/os-release ] && [ -d /nix/store ]; }; then
    echo nixos; return
  fi
  echo unknown
}
DISTRO="$(detect_distro)"
log "Detected distribution: ${DISTRO}"

make_tarball() {
  WORK="$(mktemp -d)"
  cp -a "$SRC" "$WORK/${PKG}-${VERSION}"
  tar czf "$WORK/${PKG}-${VERSION}.tar.gz" -C "$WORK" "${PKG}-${VERSION}"
}

# ======================== fallback: copy files ==============================
fallback_install() {
  local prefix="${PREFIX:-$HOME/.local}"
  local bindir="$prefix/bin" appdir="$prefix/lib/$PKG"
  local desktopdir="$prefix/share/applications" icondir="$prefix/share/icons/hicolor/scalable/apps"
  local gui_shebang="#!/usr/bin/env python3"
  command -v python3 >/dev/null 2>&1 && python3 -c 'import sys' >/dev/null 2>&1 \
    || die "python3 not found in PATH"
  if [ "$DISTRO" = "macos" ]; then
    # The GUI runs with whichever python3 can import GTK4 (usually Homebrew's).
    gui_shebang="#!$(macos_gui_python || true)"
    if [ "$gui_shebang" = "#!" ]; then
      gui_shebang=""
      warn "GTK4/PyGObject not found - installing the CLI only (GUI: brew install gtk4 pygobject3)"
    fi
  fi
  log "Installing (fallback) into $prefix"
  # Clean reinstall: drop the previous version first.
  rm -rf "$appdir/$PKG"
  rm -f "$bindir/$PKG" "$bindir/$PKG-gui"
  mkdir -p "$appdir/$PKG" "$bindir"
  cp "$SRC"/$PKG/*.py "$appdir/$PKG/"
  if [ "$DISTRO" = "macos" ] && [ -f "$SRC/data/icons/$PKG-menubar.png" ]; then
    cp "$SRC/data/icons/$PKG-menubar.png" "$appdir/$PKG/"
  fi

  cat > "$bindir/$PKG" <<EOF
#!/usr/bin/env python3
import sys
sys.path.insert(0, "$appdir")
from $PKG.cli import main
raise SystemExit(main())
EOF
  chmod 0755 "$bindir/$PKG"
  GUI_INSTALLED=0
  if [ -n "$gui_shebang" ]; then
    cat > "$bindir/$PKG-gui" <<EOF
$gui_shebang
import sys
sys.path.insert(0, "$appdir")
from $PKG.gui import main
raise SystemExit(main())
EOF
    chmod 0755 "$bindir/$PKG-gui"
    GUI_INSTALLED=1
    if [ "$DISTRO" = "macos" ]; then
      macos_app_bundle "$bindir"
    fi
  fi
  # The .desktop entry and the icon theme only make sense on Linux desktops.
  if [ "$DISTRO" != "macos" ]; then
    mkdir -p "$desktopdir" "$icondir"
    sed "s|^Exec=.*|Exec=$bindir/$PKG-gui|" "$SRC/data/$PKG.desktop" > "$desktopdir/$PKG.desktop"
    cp "$SRC/data/icons/$PKG.svg" "$icondir/$PKG.svg"
    cp "$SRC/data/icons/$PKG-symbolic.svg" "$icondir/$PKG-symbolic.svg"
    command -v update-desktop-database >/dev/null && update-desktop-database "$desktopdir" >/dev/null 2>&1 || true
    command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q -t -f "$prefix/share/icons/hicolor" >/dev/null 2>&1 || true
  fi
  echo
  if [ "$GUI_INSTALLED" = 1 ]; then
    log "Done (fallback). GUI: $bindir/$PKG-gui, CLI: $bindir/$PKG"
  else
    log "Done (fallback). CLI: $bindir/$PKG"
  fi
}

fallback_uninstall() {
  local prefix="${PREFIX:-$HOME/.local}"
  rm -rf "$prefix/lib/$PKG" "$prefix/bin/$PKG" "$prefix/bin/$PKG-gui" \
         "$prefix/share/applications/$PKG.desktop" \
         "$prefix/share/icons/hicolor/scalable/apps/$PKG.svg" \
         "$prefix/share/icons/hicolor/scalable/apps/$PKG-symbolic.svg"
  rm -rf "$HOME/Applications/USBIP Manager.app"
  log "Removed (fallback) from $prefix"
}

# ============================== Debian / Ubuntu =============================
# Non-interactive apt (no prompts, and don't wait forever for a lock).
APT_OPTS=(-o DPkg::Lock::Timeout=120 -o Dpkg::Use-Pty=0)
# Install packages showing a progress bar and the packages as they get set up.
_apt_run() {
  local pkgs=( "$@" ) total tmp pid rc=0 n cur spin=0 seen=-1
  total="$($SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y -s --no-install-recommends "${APT_OPTS[@]}" "${pkgs[@]}" 2>/dev/null | sed -n 's/^Inst \([^ ]*\).*/\1/p' | grep -c . || true)"
  total="${total:-0}"
  printf '    %s package(s) to install\n' "$total"
  tmp="$(mktemp)"
  $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
    "${APT_OPTS[@]}" "${pkgs[@]}" </dev/null >"$tmp" 2>&1 &
  pid=$!
  while kill -0 "$pid" 2>/dev/null; do
    n="$(grep -c '^Setting up ' "$tmp" 2>/dev/null || true)"; n="${n:-0}"
    if [ "$n" != "$seen" ]; then
      seen="$n"
      cur="$(grep '^Setting up ' "$tmp" 2>/dev/null | tail -1 | sed 's/^Setting up //; s/ .*//' || true)"
      [ -n "$cur" ] || cur="preparing"
    else
      spin=$(( (spin + 1) % 4 )); cur="${_SPIN:$spin:1} working"
    fi
    _bar "$n" "$total" "$cur"
    sleep 0.2
  done
  wait "$pid" || rc=$?
  printf '\r\033[K'
  if [ "$rc" -ne 0 ]; then
    printf '    %s[x]%s apt failed:\n' "$C_RED" "$C_RESET"
    grep -E '^(E:|Err:|W:)' "$tmp" 2>/dev/null | head -8 | sed 's/^/        /'
    rm -f "$tmp"; return "$rc"
  fi
  printf '    %sdone%s (%s configured)\n' "$C_GREEN" "$C_RESET" "$(grep -c '^Setting up ' "$tmp" 2>/dev/null || true)"
  rm -f "$tmp"
}
debian_deps() {
  log "Updating package lists (apt)"
  $SUDO env DEBIAN_FRONTEND=noninteractive apt-get update "${APT_OPTS[@]}" </dev/null
  log "Installing dependencies (apt)"
  _apt_run build-essential debhelper dh-python python3-all python3-setuptools \
    python3-build python3-installer \
    python3-gi gir1.2-gtk-4.0
  # The usbip tool lives in different packages: 'usbip' (Debian) or
  # 'linux-tools-common' (Ubuntu/Zorin).
  if ! command -v usbip >/dev/null 2>&1; then
    if ! _apt_run usbip >/dev/null 2>&1 && ! _apt_run linux-tools-common >/dev/null 2>&1; then
      warn "could not install 'usbip' - install it manually (usbip / linux-tools-common)"
    fi
  fi
}
debian_build_install() {
  debian_deps
  make_tarball
  cp -a "$WORK/${PKG}-${VERSION}" "$WORK/src"
  cp -a "$WORK/src/packaging/debian" "$WORK/src/debian"
  chmod +x "$WORK/src/debian/rules"
  log "Building the .deb package"
  ( cd "$WORK/src" && DEBIAN_FRONTEND=noninteractive dpkg-buildpackage -us -uc -b </dev/null )
  local deb; deb="$(ls "$WORK"/${PKG}_*_all.deb 2>/dev/null | head -1 || true)"
  [ -n "$deb" ] || die "the .deb package was not built"
  if dpkg -s "$PKG" >/dev/null 2>&1; then
    log "Reinstalling the .deb package (already installed)"
    $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y --reinstall "${APT_OPTS[@]}" "$deb" </dev/null
  else
    log "Installing the .deb package"
    $SUDO env DEBIAN_FRONTEND=noninteractive apt-get install -y "${APT_OPTS[@]}" "$deb" </dev/null
  fi
}
debian_uninstall() { $SUDO env DEBIAN_FRONTEND=noninteractive apt-get remove -y "$PKG" </dev/null || true; }

# ================================= Fedora ===================================
fedora_deps() {
  log "Installing dependencies (dnf)"
  $SUDO dnf -y install rpm-build python3-devel python3-setuptools \
    pyproject-rpm-macros python3-gobject gtk4 usbip </dev/null
}
fedora_build_install() {
  fedora_deps
  make_tarball
  mkdir -p "$WORK/rpmbuild"/{SOURCES,SPECS,BUILD,RPMS,SRPMS}
  cp "$WORK/${PKG}-${VERSION}.tar.gz" "$WORK/rpmbuild/SOURCES/"
  cp "$SRC/packaging/fedora/${PKG}.spec" "$WORK/rpmbuild/SPECS/"
  log "Building the .rpm package"
  rpmbuild --define "_topdir $WORK/rpmbuild" -ba "$WORK/rpmbuild/SPECS/${PKG}.spec" </dev/null
  local rpm; rpm="$(ls "$WORK"/rpmbuild/RPMS/noarch/*.rpm 2>/dev/null | head -1 || true)"
  [ -n "$rpm" ] || die "the .rpm package was not built"
  if rpm -q "$PKG" >/dev/null 2>&1; then
    log "Reinstalling the .rpm package (already installed)"
    $SUDO dnf -y reinstall "$rpm" </dev/null 2>/dev/null \
      || $SUDO rpm -Uvh --replacepkgs "$rpm" </dev/null
  else
    log "Installing the .rpm package"
    $SUDO dnf -y install --nogpgcheck "$rpm" </dev/null
  fi
}
fedora_uninstall() { $SUDO dnf -y remove "$PKG" </dev/null || true; }

# =================================== Arch ===================================
arch_deps() {
  log "Installing dependencies (pacman)"
  $SUDO pacman -Sy --needed --noconfirm base-devel python-build python-installer \
    python-setuptools python-wheel python-gobject gtk4 usbip </dev/null
}
arch_build_install() {
  arch_deps
  make_tarball
  mkdir -p "$WORK/build"
  cp "$SRC/packaging/arch/PKGBUILD" "$WORK/build/"
  cp "$WORK/${PKG}-${VERSION}.tar.gz" "$WORK/build/"
  log "Building and installing the package (makepkg, reinstall)"
  ( cd "$WORK/build" && makepkg -sif --noconfirm </dev/null )
}
arch_uninstall() { $SUDO pacman -Rns --noconfirm "$PKG" </dev/null || true; }

# ================================== NixOS ===================================
nixos_profile_remove() {
  local NIX=(nix --extra-experimental-features nix-command --extra-experimental-features flakes)
  local name="" line
  while IFS= read -r line; do
    case "$line" in
      Name:*)
        name="${line#Name:}"; name="${name#"${name%%[![:space:]]*}"}" ;;
      *usbipmgr-*)
        if [ -n "$name" ]; then "${NIX[@]}" profile remove "$name" >/dev/null 2>&1; return 0; fi ;;
    esac
  done < <("${NIX[@]}" profile list 2>/dev/null)
  "${NIX[@]}" profile remove "$PKG" >/dev/null 2>&1 || true
}
nixos_build_install() {
  command -v nix >/dev/null || die "nix not found in PATH"
  export NIX_CONFIG="experimental-features = nix-command flakes"
  log "Building and installing the package (nix profile, reinstall)"
  nixos_profile_remove
  ( cd "$SRC" && nix profile install ".#default" </dev/null )
}
nixos_uninstall() { nixos_profile_remove; }

# =================================== macOS ==================================
# macOS has no usbip tools and no vhci-hcd. This installs the CLI (and the
# GUI when Homebrew provides GTK4 + PyGObject) into ~/.local: servers can be
# saved, checked and listed; attaching devices is Linux-only.
macos_gui_python() {
  local candidate
  for candidate in /opt/homebrew/bin/python3 /opt/homebrew/bin/python3.* \
                   /usr/local/bin/python3 /usr/local/bin/python3.* \
                   "$(command -v python3 2>/dev/null || true)"; do
    [ -n "$candidate" ] && [ -x "$candidate" ] || continue
    if "$candidate" -c 'import gi; gi.require_version("Gtk", "4.0")' >/dev/null 2>&1; then
      printf '%s\n' "$candidate"
      return 0
    fi
  done
  return 1
}

macos_deps() {
  log "Installing dependencies (macOS)"
  if ! command -v python3 >/dev/null 2>&1 || ! python3 -c 'import sys' >/dev/null 2>&1; then
    if command -v brew >/dev/null 2>&1; then
      log "Installing python3 (Homebrew)"
      brew install python
    else
      die "python3 not found - install the Xcode command line tools (xcode-select --install) or Homebrew (https://brew.sh), then re-run"
    fi
  fi
  if command -v brew >/dev/null 2>&1; then
    if brew list --formula gtk4 pygobject3 >/dev/null 2>&1; then
      log "GTK4 + PyGObject already installed (Homebrew)"
    else
      log "Installing the GUI dependencies (Homebrew: gtk4, pygobject3)"
      brew install gtk4 pygobject3 \
        || warn "could not install gtk4/pygobject3 - continuing with the CLI only"
    fi
  else
    warn "Homebrew not found - the GUI needs 'gtk4' and 'pygobject3' (brew install gtk4 pygobject3); installing the CLI only"
  fi
  # Menu bar icon (optional): PyObjC, into the user site of the GUI python.
  local gui_python
  gui_python="$(macos_gui_python || true)"
  if [ -n "$gui_python" ]; then
    if "$gui_python" -c 'import AppKit' >/dev/null 2>&1; then
      log "PyObjC already installed (menu bar icon)"
    else
      log "Installing PyObjC for the menu bar icon (pip, user site)"
      "$gui_python" -m pip install --quiet --user --break-system-packages pyobjc-framework-Cocoa \
        || warn "could not install PyObjC - the menu bar icon will be skipped"
    fi
  fi
}

macos_build_install() {
  macos_deps
  fallback_install
}

# A minimal .app bundle so the GUI is visible in Finder / Spotlight / Launchpad.
macos_app_bundle() {
  local bindir="$1"
  local app="$HOME/Applications/USBIP Manager.app"
  local contents="$app/Contents"
  rm -rf "$app"
  mkdir -p "$contents/MacOS" "$contents/Resources"
  cat > "$contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>USBIP Manager</string>
  <key>CFBundleDisplayName</key><string>USBIP Manager</string>
  <key>CFBundleIdentifier</key><string>io.github.usbipmgr</string>
  <key>CFBundleVersion</key><string>$VERSION</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>CFBundleExecutable</key><string>usbipmgr-gui</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleIconFile</key><string>$PKG</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
</dict>
</plist>
EOF
  cat > "$contents/MacOS/usbipmgr-gui" <<EOF
#!/bin/sh
exec "$bindir/$PKG-gui" "\$@"
EOF
  chmod 0755 "$contents/MacOS/usbipmgr-gui"
  if [ -f "$SRC/data/icons/$PKG.icns" ]; then
    cp "$SRC/data/icons/$PKG.icns" "$contents/Resources/$PKG.icns"
  fi
  log "macOS app bundle: $app"
}

macos_notes() {
  log "macOS notes"
  if [ "$GUI_INSTALLED" = 1 ]; then
    printf '    - GUI: %sUSBIP Manager.app%s (Finder / Spotlight / Launchpad) or %susbipmgr-gui%s\n' \
      "$C_CYAN" "$C_RESET" "$C_GREEN" "$C_RESET"
    local gui_python
    gui_python="$(macos_gui_python || true)"
    if [ -n "$gui_python" ] && "$gui_python" -c 'import AppKit' >/dev/null 2>&1; then
      printf '    - menu bar icon: a plug in the top bar (server list / Open / Quit)\n'
    fi
  fi
  printf '    - no kernel module needed: macOS has no vhci-hcd, so attaching devices is Linux-only\n'
  printf '    - %scheck%s / %sdevices%s / %slist%s work without the usbip tool (built-in USB/IP client)\n' \
    "$C_GREEN" "$C_RESET" "$C_GREEN" "$C_RESET" "$C_GREEN" "$C_RESET"
  case ":$PATH:" in
    *":$HOME/.local/bin:"*) ;;
    *) warn "$HOME/.local/bin is not in PATH - add it: export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
  esac
}

# ============================== USB/IP stack ================================
ensure_usbip_stack() {
  log "Setting up the USB/IP stack (tools + kernel modules)"

  # 1. The vhci-hcd kernel module - install the package if it is missing.
  if ! modinfo vhci-hcd >/dev/null 2>&1; then
    case "$DISTRO" in
      debian)
        $SUDO apt-get install -y "linux-modules-extra-$(uname -r)" 2>/dev/null \
          || warn "could not install linux-modules-extra-$(uname -r)"
        ;;
      fedora)
        $SUDO dnf install -y "kernel-modules-extra-$(uname -r)" 2>/dev/null \
          || $SUDO dnf install -y kernel-modules-extra 2>/dev/null \
          || warn "could not install kernel-modules-extra"
        ;;
      arch)
        warn "vhci-hcd is missing - on Arch the module ships in the 'linux' package (update the kernel)"
        ;;
      nixos)
        warn "vhci-hcd is missing - add boot.kernelModules = [ \"vhci-hcd\" ] to your NixOS configuration"
        ;;
    esac
  fi

  # 2. Load the modules: client (vhci-hcd) and server (usbip_host).
  if modinfo vhci-hcd >/dev/null 2>&1; then
    $SUDO modprobe vhci-hcd 2>/dev/null && log "vhci-hcd module loaded" \
      || warn "could not load vhci-hcd"
  fi
  $SUDO modprobe usbip_host 2>/dev/null || true

  # 3. Load on boot (systemd modules-load.d).
  if [ -d /etc/modules-load.d ]; then
    printf 'vhci-hcd\nusbip_host\n' | $SUDO tee /etc/modules-load.d/usbipmgr.conf >/dev/null 2>&1 \
      && log "enabled module autoload (/etc/modules-load.d/usbipmgr.conf)" || true
  fi

  # 4. Check the usbip tool.
  if command -v usbip >/dev/null 2>&1; then
    log "usbip: $(usbip version 2>&1 | head -1)"
  else
    warn "the 'usbip' tool is missing - install usbip-utils / usbip / linux-tools-common"
  fi
}

# ================================== actions =================================
case "$DISTRO" in
  debian) D="debian" ;;
  fedora) D="fedora" ;;
  arch)   D="arch" ;;
  nixos)  D="nixos" ;;
  macos)  D="macos" ;;
  *)      D="unknown" ;;
esac

if [ "$UNINSTALL" = 1 ]; then
  if [ -x "$SRC/uninstall.sh" ]; then
    exec "$SRC/uninstall.sh"
  fi
  case "$D" in
    debian) debian_uninstall ;;
    fedora) fedora_uninstall ;;
    arch)   arch_uninstall ;;
    nixos)  nixos_uninstall ;;
    *)      fallback_uninstall ;;
  esac
  log "Uninstalled."
  exit 0
fi

if [ "$MODE" = "fallback" ]; then
  fallback_install
elif [ "$D" = "unknown" ]; then
  warn "Unknown distribution - using fallback mode (copying files)."
  fallback_install
elif [ "$D" = "macos" ]; then
  macos_build_install
else
  "${D}_build_install"
fi

if [ "$D" = "macos" ]; then
  macos_notes
else
  ensure_usbip_stack
fi

echo
printf '%s==>%s %s%sDone - USBIP Manager installed.%s\n' \
  "$C_BLUE" "$C_RESET" "$C_GREEN" "$C_BOLD" "$C_RESET"
if [ "$GUI_INSTALLED" = 1 ]; then
  if [ "$D" = "macos" ]; then
    printf '    %sGUI%s  %s%s%s\n' \
      "$C_BOLD" "$C_RESET" "$C_CYAN" "usbipmgr-gui" "$C_RESET"
  else
    printf '    %sGUI%s  %s%s%s  %s(menu: USBIP Manager)%s\n' \
      "$C_BOLD" "$C_RESET" "$C_CYAN" "usbipmgr-gui" "$C_RESET" "$C_YELLOW" "$C_RESET"
  fi
fi
printf '    %sCLI%s  %s%s%s %s%s%s %s%s%s %s%s%s %s%s%s %s%s%s\n' \
  "$C_BOLD" "$C_RESET" \
  "$C_CYAN" "usbipmgr" "$C_RESET" \
  "$C_GREEN" "add" "$C_RESET" \
  "$C_YELLOW" "<name>" "$C_RESET" \
  "$C_YELLOW" "<host>" "$C_RESET" \
  "$C_MAGENTA" "--busid" "$C_RESET" \
  "$C_YELLOW" "<busid>" "$C_RESET"
printf '         %s%s%s %s%s%s %s%s%s\n' \
  "$C_CYAN" "usbipmgr" "$C_RESET" \
  "$C_GREEN" "connect" "$C_RESET" \
  "$C_YELLOW" "<name>" "$C_RESET"
