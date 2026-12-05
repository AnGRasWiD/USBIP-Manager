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
- attach / detach a device (one click in the GUI, one command in the CLI;
  Linux only - macOS has no `vhci-hcd`),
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

The same script detects macOS and installs the CLI into `~/.local/bin` (add
`~/.local/bin` to your `PATH` if it is not there yet). When Homebrew is
available it also installs the GUI dependencies (`gtk4`, `pygobject3`), the
`usbipmgr-gui` command and a **USBIP Manager** app bundle in `~/Applications`
(launchable from Finder, Spotlight or Launchpad). When possible it installs
PyObjC (via pip) for a **menu bar icon** - a plug in the top bar with the
server list, Open and Quit:

```bash
./install.sh
```

macOS has no `vhci-hcd`, so **attaching devices is Linux-only**. On macOS the
tool can save servers, check whether they are reachable and list the devices
they export; `check`, `devices` and `list` work without the `usbip` tool (a
small USB/IP client is built into `usbipmgr`). Actually attaching a device on
macOS needs a client with a virtual USB host controller driver (e.g. the
[usbip-macos](https://github.com/karstx/usbip-macos) project, which requires a
special Apple entitlement or a disabled SIP) - `usbipmgr` does not provide one.

After installation:

- GUI: `usbipmgr-gui` (or the **USBIP Manager** icon in the menu on Linux),
- CLI: `usbipmgr`.

### Uninstall

```bash
./uninstall.sh                 # removes the package, files and configuration
./uninstall.sh --keep-config   # keeps ~/.config/usbipmgr (saved servers)
```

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
- on macOS: `python3` (Xcode command line tools or Homebrew); the `usbip` tool
  is not needed for `check` / `devices` / `list`; for the GUI:
  `brew install gtk4 pygobject3`; for the menu bar icon:
  `pip install --user pyobjc-framework-Cocoa`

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
usbipmgr gui                  # launch the graphical client
```

Without `--busid`, the tool uses the busid stored in the config, or the first
device exported by the server.

## Notes

- Attaching/detaching needs root (Linux). The tool uses `sudo -n` (when
  passwordless), and falls back to `pkexec` (a password dialog).
- The `vhci-hcd` kernel module is required (Linux). The program loads it
  automatically (`modprobe vhci-hcd`); the installer installs
  `linux-modules-extra` when needed and enables load-on-boot. macOS has no
  `vhci-hcd`: there the tool manages servers and lists their devices, but
  cannot attach them.
- The GUI uses the dark GTK theme (`gtk-application-prefer-dark-theme`).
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
