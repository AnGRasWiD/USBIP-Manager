# USB/IP Manager

A tiny **USB/IP** client for Linux and macOS: a small **graphical manager**
(GTK4) with an application-menu icon, plus a **CLI** to remember servers and
attach devices with a single command.

Saved servers live in `~/.config/usbipmgr/servers.json`, shared by both the CLI
and the GUI.

> [!IMPORTANT]
> **This project was generated entirely by AI** — the model **DeepSeek 4.1 Flash**.
> It is provided **"as is", without any warranty of any kind**, express or implied.
> It is **not actively developed**, and **contributions are not accepted**
> (issues and discussions are disabled; pull requests will be ignored).

## Screenshots

Two example servers, each with a device attached:

![USBIP Manager](docs/screenshots/screenshot-1.png)

![USBIP Manager](docs/screenshots/screenshot-2.png)

## Features

- list of saved USB/IP servers (name + host; the right-click menu can refresh
  or remove a server),
- server reachability check,
- view of the devices a server exports (e.g. a USB printer or storage device),
- attach / detach a device (one click in the GUI, one command in the CLI; on
  macOS through a Lima VM by default, or the usbip-macos engine with
  `--native` - see the macOS section),
- works without the `usbip` tool on macOS: `check`, `devices` and `list` use a
  small USB/IP client built into `usbipmgr`,
- graphical client launched from the menu (the "USBIP Manager" entry),
- dark GTK theme,
- menu bar icon on macOS (server list / Open / Quit),
- no Python dependencies beyond the standard library (the GUI uses the system
  GTK4; the optional macOS menu bar icon uses PyObjC).

## Install

### Automatic (any distribution)

A single script detects the distribution, installs the dependencies, builds the
native package (deb / rpm / pkg.tar.zst / nix) and installs it. It also sets up
the USB/IP stack: the `usbip` tools, the `vhci-hcd` + `usbip_host` kernel
modules and their load-on-boot config.

```bash
./install.sh
```

Running it through `sudo` also works (the build is dropped back to the regular
user). To install without building a package (copies files into `~/.local`):

```bash
./install.sh --fallback
./install.sh --fallback --prefix /usr/local
```

### macOS

On a Mac, USBIP Manager runs inside a small Linux machine that the installer
sets up for you (using a tool called [Lima](https://lima-vm.io)).

**Why a Linux machine?** USB/IP needs a special driver that macOS does not
let normal programs use. The usual workaround is to switch off a macOS
protection called SIP - we do not want to ask you to do that. Inside a small
Linux machine this driver is completely normal, so everything simply works.
The machine can also see your Mac home folder, so sharing files is easy.

**You do not have to change anything in macOS** - no SIP disabling, nothing.

```bash
./install.sh
```

Step by step, the installer:

1. installs Lima (using Homebrew or MacPorts - if you have neither, it tells
   you what to install first),
2. creates a Linux machine named `usbipmgr` - **Debian by default**, because
   almost every program works on Debian and it is nice and light,
3. installs USBIP Manager inside that machine,
4. puts the **USBIP Manager** app on your Mac (Launchpad, Spotlight or
   `~/Applications`) and adds the little plug icon to the menu bar.

After that you have:

- the app - open "USBIP Manager" like any other Mac app,
- the command `usbipmgr` in the terminal (for example `usbipmgr connect rpi`),
- the Linux machine itself - run `limactl shell usbipmgr` for a terminal
  inside it. The machine has its own home folder (that is where its files and
  the programs you install live), and your Mac home folder is shared into it
  at `/machome` (read-write), so you can move files in and out easily.

Re-running the installer only updates USBIP Manager itself - the Linux
machine, its image and everything you installed inside it are left alone.
To update the machine itself, do it whenever you like:

```bash
limactl shell usbipmgr -- bash -lc 'sudo apt update && sudo apt full-upgrade'
```

#### Prefer a different Linux?

Debian is the default. If you would rather have Fedora, Alpine or Arch:

```bash
./install.sh --distro fedora     # or: alpine, arch
```

There can only be one machine at a time. To switch, first remove the old one
(`./uninstall.sh`), then install again with the Linux you want.

#### Installing your own programs (scanners, printers, anything)

Once a device is attached (the "Connect" button in the app, or
`usbipmgr connect <server>`), it appears inside the Linux machine - so any
program you install there can use it.

A complete example - a scanner app with the manufacturer's driver:

1. Attach the device: click "Connect" in the app (or run
   `usbipmgr connect rpi`).
2. Open a terminal inside the Linux machine: `limactl shell usbipmgr`.
3. Install the app:
   `sudo apt update && sudo apt install simple-scan sane-utils`.
4. Install the driver you downloaded: your Mac's Downloads folder is at
   `/machome/Downloads` inside the machine, so for example:
   `sudo apt install /machome/Downloads/brother-scanner.deb`.
   The driver has to be a **Linux** package, and on Apple Silicon it has to be
   for **arm64 / aarch64** - macOS drivers or Intel-Linux drivers will not
   work in the machine.
5. Check that the device is seen: `scanimage -L` (for a printer: `lsusb`,
   `lpstat -p`).

   > **Old 32-bit drivers on Apple Silicon:** some vendor packages (for
   > example, the Brother drivers for older printers and scanners) are 32-bit
   > only. The machine can still run them - enable 32-bit packages and
   > emulation once:
   > `sudo dpkg --add-architecture i386 && sudo apt install qemu-user-static binfmt-support`
   > - then install the `.i386.deb` files (or the 32-bit program) normally.

   > **Scanner hangs after an interrupted scan?** Some vendor drivers (for
   > example Brother's) leave a stuck lock behind when a scan is interrupted,
   > and every following scan waits on it forever. Re-attaching the device
   > (`usbipmgr connect <server>`) clears it, and the scanner icon created by
   > `usbipmgr apps` clears it automatically every time you open it.

   > **Scanner tip:** set the page size in the scanner app to **A4**
   > explicitly - the automatic page-size detection can crop a blank page
   > down to nothing. A full A4 page takes about half a minute (the vendor
   > driver runs through emulation on Apple Silicon), so 150-300 dpi is a
   > good choice.

   > **Scanner hangs after the first page?** Some Brother backends default
   > the scan source to the document feeder (ADF) even on flatbed-only
   > models - the app then waits forever for the next sheet. Set the source
   > to **FlatBed** (XSane has such a selector) or scan from the command
   > line:
   > `limactl shell usbipmgr -- scanimage --source FlatBed --resolution 300 --format=png > ~/Downloads/scan.png`
6. Use it. Command-line tools can write straight to your Mac home folder:
   `scanimage --format=png > /machome/Downloads/scan.png`.
   Graphical programs need a screen on the Mac; the simplest way is XQuartz:
   install it once (`brew install --cask xquartz`, then log out and back in)
   and start the program over SSH (this needs `xauth` in the machine once:
   `sudo apt install xauth`):

   ```bash
   ssh -F <(limactl show-ssh --format=config usbipmgr) -X lima-usbipmgr simple-scan
   ```

#### Program icons on the Mac

Graphical programs you install in the Linux machine can get normal macOS
icons (Launchpad, Spotlight). After installing or removing programs in the
machine, run:

```bash
usbipmgr apps
```

The icons are made from the program's own Linux entry (`.desktop` file).
They are refreshed automatically:

- every time the USBIP Manager app starts, and
- **once an hour in the background**: the installer registers a launchd job
  (the macOS cron) that runs `usbipmgr apps` - you can see it with
  `launchctl list | grep usbipmgr`, its log is `/tmp/usbipmgr-apps-sync.log`,
  and `./uninstall.sh` removes it together with the VM.

Their windows are shown with [XQuartz](https://www.xquartz.org)
(`brew install --cask xquartz`, then log out and back in - needed only once);
if XQuartz is missing, the icon tells you.

#### Starting and stopping the machine

The Linux machine does **not** start automatically. You start it when you
need it:

| Command | What it does |
|---|---|
| `usbipmgr vm start` | start the machine now |
| `usbipmgr vm stop` | stop the machine now |
| `usbipmgr vm status` | show whether it is running, and the autostart setting |
| `usbipmgr vm autostart on` | let commands start it automatically when they need it |
| `usbipmgr vm autostart off` | never start it automatically (the default) |

With automatic start off, commands that need the machine (`usbipmgr connect`,
`usbipmgr apps`) tell you to start it first; `usbipmgr check` and
`usbipmgr devices` keep working because they only talk to the server over the
network.

#### Native host install (advanced)

If you prefer everything on the Mac itself (`--native`): the GTK4 GUI, the
app bundle, the menu bar icon and the
[usbip-macos](https://github.com/karstx/usbip-macos) engine for attaching
(CLI only - no second GUI; skip it with `--no-usbip-macos`):

```bash
./install.sh --native
```

> [!WARNING]
> **Native attaching requires SIP disabled.** macOS only lets privileged code
> create a virtual USB host controller, so `csrutil disable` is needed. That
> lowers the system's security - do it consciously, and turn it back on when
> you are done. This does **not** apply to the default Linux machine install.
>
> How to disable SIP:
> 1. Reboot into Recovery - Apple Silicon: hold the power button until
>    **Options** appears; Intel: hold **⌘R** while booting.
> 2. Open **Utilities → Terminal** and run `csrutil disable`.
> 3. Reboot. To re-enable later: the same steps with `csrutil enable`.

Requirements: macOS 13+ and Homebrew or MacPorts (to install Lima). On older
macOS the installer falls back to `--native`.

### Uninstall

```bash
./uninstall.sh                 # removes the program (keeps saved servers)
./uninstall.sh --keep-config   # same as the default (kept for clarity)
./uninstall.sh --purge         # removes everything, including the saved servers
```

On macOS the default (Lima) install is removed together with its **Lima VM**
(`limactl delete usbipmgr`); Lima itself and the Homebrew/MacPorts packages are
left in place.

### Distribution packages (manual)

| Distribution | File | Build |
|--------------|------|-------|
| Arch         | `packaging/arch/PKGBUILD` | `makepkg -si` |
| Fedora       | `packaging/fedora/usbipmgr.spec` | `rpmbuild -ba usbipmgr.spec` |
| Debian       | `packaging/debian/` | copy to `debian/` and `dpkg-buildpackage -us -uc -b` |
| NixOS        | `flake.nix` + `packaging/nix/package.nix` | `nix build` / `nix profile install .#default` |

> **No AUR.** Every package builds from this repository's own source and uses
> only the official distribution repositories. The AUR is never used.

On NixOS, add it to your configuration (the flake lives in the project root):

```nix
{
  inputs.usbipmgr.url = "path:/path/to/usbipmgr";
  # ...
  imports = [ inputs.usbipmgr.nixosModules.default ];
}
```

### Dependencies

- `python3`
- `usbip` (Debian: `usbip`, Ubuntu/Zorin: `linux-tools-common`, Fedora/Arch: `usbip`)
- for the GUI: `gtk4` + `python3-gi` (Debian: `python3-gi`, `gir1.2-gtk-4.0`;
  Fedora: `python3-gobject`, `gtk4`; Arch: `python-gobject`, `gtk4`)
- on macOS: [Lima](https://lima-vm.io) (installed by the script via Homebrew or
  MacPorts) for the default Debian VM; with `--native`: `python3`, Homebrew
  `gtk4` + `pygobject3` for the GUI, PyObjC for the menu bar icon and Rust to
  build the usbip-macos engine

## CLI usage

```bash
# add a server (remembered in ~/.config/usbipmgr/servers.json)
usbipmgr add my-server 192.168.1.10 --busid 1-1.2.1

usbipmgr list                 # list saved servers
usbipmgr devices my-server    # what devices the server sees
usbipmgr check my-server      # is the server reachable
usbipmgr connect my-server    # attach (single command)
usbipmgr disconnect my-server # detach
usbipmgr ports                # what is attached right now
usbipmgr remove my-server     # remove from the list
usbipmgr apps                 # macOS icons for the programs installed in the VM
usbipmgr gui                  # launch the graphical client
```

Without `--busid`, the tool uses the busid stored in the config, or the first
device exported by the server.

## Notes

- Attaching/detaching needs root (Linux). The tool uses `sudo -n` (when
  passwordless), and falls back to `pkexec` (a password dialog).
- The `vhci-hcd` kernel module is required for attaching (Linux). The program
  loads it automatically (`modprobe vhci-hcd`); the installer installs
  `linux-modules-extra` when needed and enables load-on-boot. On macOS the
  default install runs everything inside a Lima VM whose kernel has
  `vhci-hcd`; the native mode uses the usbip-macos engine and needs SIP
  disabled - see the macOS section.
- The GUI uses the dark GTK theme.
- No need to print a test page - after attaching, just check `lsusb` / `/dev/usb/lp*`.

## Testing

```bash
make test
```

## License

[WTFPL](LICENSE) — Do What The Fuck You Want To Public License.

## Notice

This project was generated by the AI model **DeepSeek 4.1 Flash** and is provided
**"as is"**, without warranty. It is **finished and unmaintained**: there is no
roadmap, no support and no maintenance. **Contributions are not accepted** —
issues and discussions are disabled and pull requests will be ignored. If you want
to build on it, **fork it** (the WTFPL license allows anything).
