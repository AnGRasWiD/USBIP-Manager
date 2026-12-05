#!/usr/bin/env bash
#
# usbipmgr installer.
#
# By default (auto): detect the distribution, install the required dependencies,
# build the native package (deb / rpm / pkg.tar.zst / nix) and install it.
# On macOS it sets up a Lima VM (Debian) and installs the tool inside it.
#
#   ./install.sh                    # auto: deps + package + install
#   ./install.sh --uninstall        # remove the installed package
#   ./install.sh --fallback         # no package: copy files into ~/.local
#   ./install.sh --fallback --prefix /usr/local
#   ./install.sh --native           # macOS: host install (usbip-macos engine)
#   ./install.sh --distro alpine    # macOS: Lima VM distro (debian default)
#   ./install.sh --no-usbip-macos   # macOS: skip building the attach engine
#   ./install.sh --no-scanner       # macOS: skip the scanner setup in the VM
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
WITH_USBIP_MACOS=1
WITH_SCANNER=1
USBIP_MACOS_ENGINE=""
MACOS_MODE="lima"
LIMA_DISTRO="debian"
LIMA_INSTANCE="usbipmgr"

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
    --no-usbip-macos) WITH_USBIP_MACOS=0 ;;
    --no-scanner) WITH_SCANNER=0 ;;
    --native)    MACOS_MODE="native" ;;
    --distro)    LIMA_DISTRO="${2:?missing value for --distro}"; shift ;;
    -h|--help)   sed -n '3,18p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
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
  if [ "$DISTRO" = "macos" ]; then
    macos_usbip_engine "$appdir/usbip-macos"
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
# Default: a Lima VM (Debian) that shares the Mac home directory and runs the
# tool inside it - attaching works there (the VM kernel has vhci-hcd), with no
# SIP changes. --native installs on the host instead: the GTK GUI plus the
# usbip-macos engine (attaching on the host needs SIP disabled).

# --- Lima (default macOS mode) ---------------------------------------------
macos_lima_ensure() {
  if command -v limactl >/dev/null 2>&1; then
    log "Lima already installed ($(limactl --version 2>/dev/null | head -1))"
    return 0
  fi
  if command -v brew >/dev/null 2>&1; then
    log "Installing Lima (Homebrew)"
    brew install lima || { warn "could not install Lima"; return 1; }
  elif command -v port >/dev/null 2>&1; then
    log "Installing Lima (MacPorts)"
    $SUDO port install lima || { warn "could not install Lima"; return 1; }
  else
    warn "Lima is not installed, and neither Homebrew nor MacPorts was found."
    warn "Install one of them first and re-run this script:"
    warn "  Homebrew  https://brew.sh          -> brew install lima"
    warn "  MacPorts  https://www.macports.org -> sudo port install lima"
    return 1
  fi
  command -v limactl >/dev/null 2>&1
}

macos_lima_vm() {
  local distro="$LIMA_DISTRO"
  case "$distro" in
    arch) distro="archlinux" ;;  # the Lima template name
  esac
  local mounts='.mounts = [{"location": "~", "mountPoint": "/machome", "writable": true}]'
  if limactl list --quiet 2>/dev/null | grep -qx "$LIMA_INSTANCE"; then
    log "Lima VM '$LIMA_INSTANCE' already exists"
    # Older machines mount the Mac home at /Users/<name>; move it to /machome.
    if ! grep -q "machome" "$HOME/.lima/$LIMA_INSTANCE/lima.yaml" 2>/dev/null; then
      log "Moving the shared Mac home to /machome (restarting the VM)"
      limactl stop "$LIMA_INSTANCE" >/dev/null 2>&1 || true
      limactl edit --set "$mounts" "$LIMA_INSTANCE" >/dev/null 2>&1 || true
      limactl start "$LIMA_INSTANCE" --tty=false >/dev/null 2>&1 || true
    fi
  else
    log "Creating the Lima VM '$LIMA_INSTANCE' ($distro) - this downloads an image"
    limactl start --name="$LIMA_INSTANCE" --tty=false \
      --set "$mounts" \
      "template://$distro" || { warn "could not start the Lima VM"; return 1; }
  fi
  limactl list --quiet 2>/dev/null | grep -qx "$LIMA_INSTANCE"
}

macos_lima_provision() {
  log "Installing usbipmgr inside the VM (this takes a few minutes)"
  tar czf - -C "$SRC" --exclude .git . | \
    limactl shell "$LIMA_INSTANCE" -- bash -lc '
      set -e
      rm -rf /tmp/usbipmgr-src
      mkdir -p /tmp/usbipmgr-src
      tar xzf - -C /tmp/usbipmgr-src
      cd /tmp/usbipmgr-src
      ./install.sh
      rm -rf /tmp/usbipmgr-src
    ' || { warn "could not install usbipmgr inside the VM"; return 1; }
}

macos_lima_kernel() {
  # The Debian "cloud" kernel that Lima boots has no USB modules at all. The
  # generic kernel ships vhci-hcd, so install it and drop the cloud kernels -
  # then the generic one becomes the default and is booted.
  if limactl shell "$LIMA_INSTANCE" -- bash -lc 'modinfo vhci-hcd >/dev/null 2>&1'; then
    return 0
  fi
  log "vhci-hcd is missing in the VM - installing a kernel that has it"
  case "$LIMA_DISTRO" in
    debian)
      local script
      script="$(mktemp)"
      cat > "$script" <<'VMSCRIPT'
set -e
arch="$(dpkg --print-architecture)"
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq "linux-image-$arch"
cloud="$(dpkg-query -W -f='${Package}\n' 'linux-image-*cloud-*' 2>/dev/null | tr '\n' ' ')"
if [ -n "$cloud" ]; then
  sudo DEBIAN_FRONTEND=noninteractive apt-get purge -y -qq $cloud
fi
sudo update-grub >/dev/null 2>&1 || true
VMSCRIPT
      limactl shell "$LIMA_INSTANCE" -- sudo bash -s < "$script" \
        || { warn "could not install the generic kernel"; rm -f "$script"; return 1; }
      rm -f "$script"
      log "Rebooting the VM to boot the new kernel"
      limactl stop "$LIMA_INSTANCE" >/dev/null 2>&1 || true
      limactl start "$LIMA_INSTANCE" --tty=false >/dev/null 2>&1 \
        || { warn "could not restart the VM"; return 1; }
      ;;
    fedora)
      limactl shell "$LIMA_INSTANCE" -- bash -lc 'sudo dnf install -y kernel-modules-extra' \
        || { warn "could not install kernel-modules-extra"; return 1; }
      ;;
    *)
      warn "vhci-hcd is missing in the VM - attaching may not work on this distro"
      return 1
      ;;
  esac
  limactl shell "$LIMA_INSTANCE" -- bash -lc 'sudo modprobe vhci-hcd && modinfo vhci-hcd | head -1' \
    || { warn "vhci-hcd is still missing in the VM"; return 1; }
}

# An hourly refresh of the VM app icons, as a launchd job (the macOS cron).
macos_lima_schedule() {
  local agent="$HOME/Library/LaunchAgents/io.github.usbipmgr.apps-sync.plist"
  local label="io.github.usbipmgr.apps-sync"
  mkdir -p "$HOME/Library/LaunchAgents"
  cat > "$agent" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>$label</string>
  <key>ProgramArguments</key>
  <array>
    <string>$HOME/.local/bin/$PKG</string>
    <string>apps</string>
  </array>
  <key>StartInterval</key><integer>3600</integer>
  <key>StandardOutPath</key><string>/tmp/$PKG-apps-sync.log</string>
  <key>StandardErrorPath</key><string>/tmp/$PKG-apps-sync.log</string>
</dict>
</plist>
EOF
  launchctl bootout "gui/$(id -u)/$label" >/dev/null 2>&1 || true
  launchctl bootstrap "gui/$(id -u)" "$agent" >/dev/null 2>&1 \
    || launchctl load "$agent" >/dev/null 2>&1 \
    || warn "could not schedule the hourly app-icon refresh"
}

# The scanner program and every fix it needs inside the VM. The vendor driver
# itself is NOT installed here - install it yourself from its own installer
# (see the README). Skipped with --no-scanner.
macos_lima_scanner() {
  if [ "$WITH_SCANNER" != 1 ]; then
    log "Skipping the scanner setup (--no-scanner)"
    return
  fi
  log "Setting up scanning in the VM (this takes a few minutes)"
  limactl shell "$LIMA_INSTANCE" -- sudo bash -s <<'VMSCRIPT' \
    || warn "could not finish the scanner setup - you can re-run ./install.sh"
set -e
export DEBIAN_FRONTEND=noninteractive
# 32-bit support: the vendor scanner drivers are usually i386-only.
dpkg --add-architecture i386
apt-get update -qq
apt-get install -y -qq qemu-user-static binfmt-support gscan2pdf \
  sane-utils:i386 gnome-themes-extra >/dev/null
# English locale (gscan2pdf warns about unknown locales).
sed -i 's/^# *en_US.UTF-8 UTF-8/en_US.UTF-8 UTF-8/' /etc/locale.gen
locale-gen >/dev/null
grep -q '^LANG=en_US.UTF-8' /etc/environment || echo 'LANG=en_US.UTF-8' >> /etc/environment
# Bridge: the native SANE cannot load the 32-bit vendor driver, so the 32-bit
# saned shares the scanner and the native apps reach it over the network.
sed -i 's/^#net$/net/' /etc/sane.d/dll.conf
grep -qx localhost /etc/sane.d/net.conf || echo localhost >> /etc/sane.d/net.conf
systemctl enable --now saned.socket >/dev/null 2>&1 || true
VMSCRIPT
  # Dark theme for the GTK apps in the machine (needs the user session bus).
  limactl shell "$LIMA_INSTANCE" -- bash -lc \
    'gsettings set org.gnome.desktop.interface gtk-theme Adwaita-dark' \
    >/dev/null 2>&1 || true
  # ImageMagick is only a dependency of gscan2pdf; its "display" tool would
  # get a confusing Mac icon of its own. Hide it with a user-level entry
  # (which overrides the system one in the app sync).
  limactl shell "$LIMA_INSTANCE" -- bash -lc '
    mkdir -p ~/.local/share/applications
    for f in /usr/share/applications/display-*.desktop; do
      [ -e "$f" ] || continue
      { echo "[Desktop Entry]"; grep -E "^(Type|Name|Exec|Icon)=" "$f"; echo NoDisplay=true; } \
        > ~/.local/share/applications/"$(basename "$f")"
    done' >/dev/null 2>&1 || true
  log "Scanning is ready (gscan2pdf is installed in the machine)"
}

macos_lima_install() {
  macos_lima_ensure || return 1
  macos_lima_vm || return 1
  macos_lima_provision || return 1
  macos_lima_kernel || warn "the VM cannot attach devices yet - re-run ./install.sh"
  macos_lima_scanner
  # The host side: CLI + GTK GUI + app bundle + menu bar icon. Attaching is
  # routed to the VM by usbipmgr itself, so the usbip-macos engine is skipped.
  WITH_USBIP_MACOS=0
  macos_deps
  fallback_install
  # xauth lets graphical programs run over X11; then create their macOS icons.
  limactl shell "$LIMA_INSTANCE" -- bash -lc 'sudo apt-get install -y -qq xauth' \
    >/dev/null 2>&1 || true
  "$HOME/.local/bin/$PKG" apps >/dev/null 2>&1 || true
  macos_lima_schedule
}

macos_lima_notes() {
  log "macOS notes (Lima VM)"
  printf '    - VM: %slima %s%s (%s) - attach/detach run inside it\n' \
    "$C_CYAN" "$LIMA_INSTANCE" "$C_RESET" "$LIMA_DISTRO"
  printf '    - CLI: %susbipmgr%s (connect / disconnect go through the VM)\n' \
    "$C_GREEN" "$C_RESET"
  printf '    - shell: %slimactl shell %s%s; the Mac home is shared at %s/machome%s\n' \
    "$C_GREEN" "$LIMA_INSTANCE" "$C_RESET" "$C_CYAN" "$C_RESET"
  printf '    - GUI apps from the VM: %susbipmgr apps%s refreshes their icons hourly (XQuartz for windows)\n' \
    "$C_GREEN" "$C_RESET"
  if [ "$WITH_SCANNER" = 1 ]; then
    printf '    - scanning: %sgscan2pdf%s is set up in the machine (install your driver, see the README)\n' \
      "$C_GREEN" "$C_RESET"
  fi
  printf '    - attaching works without disabling SIP\n'
  case ":$PATH:" in
    *":$HOME/.local/bin:"*) ;;
    *) warn "$HOME/.local/bin is not in PATH - add it: export PATH=\"\$HOME/.local/bin:\$PATH\"" ;;
  esac
}

# --- native host install (--native) ----------------------------------------
# Installs the CLI and (with Homebrew) the GTK GUI into ~/.local, plus the
# usbip-macos engine for attaching. Attaching on the host needs SIP disabled.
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

# The attach engine for macOS: usbip-macos (CLI only, built from its source).
# It is the only way to create a virtual USB host controller on macOS.
macos_usbip_engine() {
  local engine="$1"
  if [ "$WITH_USBIP_MACOS" != 1 ]; then
    log "Skipping the usbip-macos engine"
    return
  fi
  if [ -x "$engine" ]; then
    log "usbip-macos engine already built: $engine"
    USBIP_MACOS_ENGINE="$engine"
    return
  fi
  log "Building the usbip-macos engine (macOS attach; this takes a few minutes)"
  local code
  code="$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 \
    https://api.github.com/repos/karstx/usbip-macos || true)"
  if [ "$code" = "404" ]; then
    warn "the usbip-macos project is no longer on GitHub (404) - skipping the attach engine; attaching will be unavailable"
    return
  fi
  if ! command -v cargo >/dev/null 2>&1; then
    if command -v brew >/dev/null 2>&1; then
      log "Installing Rust (Homebrew)"
      brew install rust \
        || { warn "could not install Rust - skipping the usbip-macos engine"; return; }
    else
      warn "Rust (cargo) not found and no Homebrew - skipping the usbip-macos engine (attach will be unavailable)"
      return
    fi
  fi
  local build
  build="$(mktemp -d)"
  if ! git clone --depth 1 https://github.com/karstx/usbip-macos "$build/src" >/dev/null 2>&1; then
    warn "could not clone usbip-macos - skipping the engine (attach will be unavailable)"
    rm -rf "$build"
    return
  fi
  if ( cd "$build/src" && cargo build --release </dev/null >/dev/null 2>&1 ); then
    cp "$build/src/target/release/usbip-macos" "$engine" && chmod 0755 "$engine"
    USBIP_MACOS_ENGINE="$engine"
    log "usbip-macos engine installed: $engine"
  else
    warn "building usbip-macos failed - skipping the engine (attach will be unavailable)"
  fi
  rm -rf "$build"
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
  if [ -n "$USBIP_MACOS_ENGINE" ]; then
    printf '    - attach engine: usbip-macos (attaching needs SIP disabled - see the README)\n'
  else
    printf '    - attach engine: not installed - attaching on macOS is unavailable\n'
  fi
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

  # 5. Let normal users access devices attached over USB/IP (udev).
  if [ -d /etc/udev/rules.d ]; then
    if [ ! -e /etc/udev/rules.d/60-$PKG.rules ]; then
      printf 'SUBSYSTEM=="usb", DEVPATH=="*vhci_hcd*", MODE="0666"\n' \
        | $SUDO tee /etc/udev/rules.d/60-$PKG.rules >/dev/null 2>&1 || true
    fi
    $SUDO udevadm control --reload-rules >/dev/null 2>&1 || true
    $SUDO udevadm trigger --subsystem-match=usb >/dev/null 2>&1 || true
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
  MACOS_VERSION="$(sw_vers -productVersion 2>/dev/null | cut -d. -f1)"
  if [ "$MACOS_MODE" != "native" ] && [ "${MACOS_VERSION:-0}" -lt 13 ]; then
    warn "Lima needs macOS 13 or newer - this Mac runs $(sw_vers -productVersion 2>/dev/null)."
    warn "Falling back to --native (install on the host)."
    MACOS_MODE="native"
  fi
  if [ "$MACOS_MODE" = "native" ]; then
    macos_build_install
  else
    macos_lima_install || die "the Lima-based install failed - see the messages above (or use --native)"
  fi
else
  "${D}_build_install"
fi

if [ "$D" = "macos" ]; then
  if [ "$MACOS_MODE" = "native" ]; then macos_notes; else macos_lima_notes; fi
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
if [ "$D" = "macos" ] && [ "$MACOS_MODE" = "lima" ]; then
  printf '    %sVM%s   %s%s%s %s%s%s %s%s%s %s%s%s %s%s%s\n' \
    "$C_BOLD" "$C_RESET" \
    "$C_CYAN" "usbipmgr" "$C_RESET" \
    "$C_GREEN" "vm" "$C_RESET" \
    "$C_YELLOW" "start" "$C_RESET" \
    "$C_MAGENTA" "|" "$C_RESET" \
    "$C_YELLOW" "stop" "$C_RESET"
  printf '         %s%s%s %s%s%s %s%s%s %s%s%s %s%s%s %s%s%s\n' \
    "$C_CYAN" "usbipmgr" "$C_RESET" \
    "$C_GREEN" "vm" "$C_RESET" \
    "$C_YELLOW" "autostart" "$C_RESET" \
    "$C_MAGENTA" "on" "$C_RESET" \
    "$C_MAGENTA" "|" "$C_RESET" \
    "$C_YELLOW" "off" "$C_RESET"
fi
