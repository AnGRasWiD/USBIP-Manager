"""usbipmgr command-line interface.

Examples:
    usbipmgr add my-server 192.168.1.10 --busid 1-1.2.1
    usbipmgr list
    usbipmgr devices my-server
    usbipmgr check my-server
    usbipmgr connect my-server
    usbipmgr disconnect my-server
"""

from __future__ import annotations

import argparse
import sys

from . import __app_name__, __version__, core


def _print_servers() -> None:
    srv_list = core.servers()
    if not srv_list:
        print("No saved servers. Add one: usbipmgr add <name> <host>")
        return
    width = max(len(s.get("name", "")) for s in srv_list)
    for srv in srv_list:
        name = srv.get("name", "")
        host = srv.get("host", "")
        busid = srv.get("busid") or "-"
        print(f"{name.ljust(width)}  {host}  (busid: {busid})")


def _need_server(name: str) -> dict:
    srv = core.find_server(name)
    if srv is None:
        raise core.UsbipError(f"unknown server '{name}' (add it: usbipmgr add {name} <host>)")
    return srv


def cmd_add(args: argparse.Namespace) -> int:
    srv, created = core.add_server(args.name, args.host, busid=args.busid, port=args.port)
    print(("Added" if created else "Updated") + f": {srv['name']} -> {srv['host']}")
    if srv.get("busid"):
        print(f"  busid: {srv['busid']}")
    print(f"  config: {core.config_path()}")
    return 0


def cmd_remove(args: argparse.Namespace) -> int:
    if core.remove_server(args.name):
        print(f"Removed: {args.name}")
        return 0
    print(f"Unknown server '{args.name}'", file=sys.stderr)
    return 1


def cmd_list(args: argparse.Namespace) -> int:
    _print_servers()
    return 0


def cmd_devices(args: argparse.Namespace) -> int:
    srv = _need_server(args.name)
    if not core.check_host(srv["host"], int(srv.get("port") or core.DEFAULT_PORT)):
        print(f"{srv['host']} is unreachable", file=sys.stderr)
        return 1
    devices = core.remote_devices(srv["host"], port=int(srv.get("port") or core.DEFAULT_PORT))
    attached = {p.get("busid"): p.get("port") for p in core.attached_for(srv["host"])}
    if not devices:
        if attached:
            print(f"{srv['host']}: the device is already attached locally (port {', '.join(attached.values())})")
        else:
            print(f"{srv['host']}: no exported devices")
        return 0
    for dev in devices:
        mark = " [attached]" if dev["busid"] in attached else ""
        print(f"{dev['busid']}  {dev['name']}  ({dev['id']}){mark}")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    names = [args.name] if args.name else [s.get("name") for s in core.servers()]
    if not names:
        print("No saved servers.", file=sys.stderr)
        return 1
    rc = 0
    for name in names:
        srv = _need_server(name)
        status = core.server_status(srv)
        state = "online" if status["online"] else "offline"
        detail = f"{len(status['devices'])} device(s)" if status["online"] else ""
        conn = f", attached ports: {', '.join(p['port'] for p in status['attached'])}" if status["attached"] else ""
        print(f"{name}: {state} ({srv['host']}) {detail}{conn}")
        if not status["online"]:
            rc = 1
    return rc


def cmd_connect(args: argparse.Namespace) -> int:
    srv = _need_server(args.name)
    if not core.check_host(srv["host"], int(srv.get("port") or core.DEFAULT_PORT)):
        print(f"{srv['host']} is unreachable", file=sys.stderr)
        return 1
    busid = core.resolve_busid(srv, args.busid)
    port = core.attach(srv["host"], busid, port=int(srv.get("port") or core.DEFAULT_PORT))
    if core.IS_MACOS:
        where = "the Lima VM" if core.macos_backend() == "lima" else "usbip-macos"
        print(f"Attached {srv['name']} ({srv['host']}, busid {busid}) via {where}")
    else:
        print(f"Attached {srv['name']} ({srv['host']}, busid {busid}) on port {port}")
    return 0


def cmd_disconnect(args: argparse.Namespace) -> int:
    srv = _need_server(args.name)
    count = core.detach_server(srv["host"])
    if count == 0:
        print(f"{srv['name']}: nothing was attached")
    else:
        print(f"Detached {count} device(s) from {srv['name']}")
    return 0


def cmd_ports(args: argparse.Namespace) -> int:
    ports = core.attached()
    if not ports:
        print("No attached USB/IP devices.")
        return 0
    for port in ports:
        print(f"port {port['port']}: {port['name']} ({port['id']}) <- {port['host'] or '?'}/{port['busid'] or '?'}")
    return 0


def cmd_apps(args: argparse.Namespace) -> int:
    if not core.IS_MACOS:
        print("error: 'usbipmgr apps' works on macOS only", file=sys.stderr)
        return 1
    result = core.sync_vm_apps()
    if result.get("skipped"):
        print("The Linux machine is not running - start it with 'usbipmgr vm start'.")
        return 0
    created = result.get("created", [])
    removed = result.get("removed", [])
    if created:
        print(f"Synced {len(created)} app icon(s):")
        for name in created:
            print(f"  {name}")
    else:
        print("No graphical programs found in the machine - nothing to sync.")
    for name in removed:
        print(f"Removed: {name}")
    return 0


def cmd_vm(args: argparse.Namespace) -> int:
    if not core.IS_MACOS:
        print("error: 'usbipmgr vm' works on macOS only", file=sys.stderr)
        return 1
    if args.vm_command == "start":
        core.vm_start()
        print("The Linux machine is running.")
    elif args.vm_command == "stop":
        core.vm_stop()
        print("The Linux machine is stopped.")
    elif args.vm_command == "status":
        running = core.lima_running()
        autostart = core.vm_autostart()
        print(f"machine:   {'running' if running else 'stopped'}")
        print(f"autostart: {'on' if autostart else 'off'}")
    elif args.vm_command == "autostart":
        enabled = args.state == "on"
        core.set_vm_autostart(enabled)
        print(f"Automatic start is now {'on' if enabled else 'off'}.")
    return 0


def cmd_gui(args: argparse.Namespace) -> int:
    try:
        from .gui import main as gui_main
    except ImportError as exc:
        print(f"error: the GUI needs GTK4 + PyGObject ({exc})", file=sys.stderr)
        return 1
    return gui_main(sys.argv[:1])


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="usbipmgr",
        description=f"{__app_name__} {__version__} - USB/IP client (CLI).",
    )
    parser.add_argument("-V", "--version", action="version", version=f"usbipmgr {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("add", help="add or update a server")
    p.add_argument("name")
    p.add_argument("host")
    p.add_argument("--busid", help="device busid on the server (optional)")
    p.add_argument("--port", type=int, default=core.DEFAULT_PORT)
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("remove", aliases=["rm", "delete"], help="remove a server")
    p.add_argument("name")
    p.set_defaults(func=cmd_remove)

    p = sub.add_parser("list", aliases=["ls"], help="list saved servers")
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("devices", help="show devices exported by a server")
    p.add_argument("name")
    p.set_defaults(func=cmd_devices)

    p = sub.add_parser("check", aliases=["status"], help="check server reachability")
    p.add_argument("name", nargs="?")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("connect", help="attach a device from a server")
    p.add_argument("name")
    p.add_argument("--busid", help="specific device (defaults to the stored busid or the first one)")
    p.set_defaults(func=cmd_connect)

    p = sub.add_parser("disconnect", help="detach a server's devices")
    p.add_argument("name")
    p.set_defaults(func=cmd_disconnect)

    p = sub.add_parser("ports", help="show currently attached devices")
    p.set_defaults(func=cmd_ports)

    p = sub.add_parser("apps", help="create macOS icons for programs installed in the VM")
    p.set_defaults(func=cmd_apps)

    p = sub.add_parser("vm", help="control the Linux machine (macOS)")
    vm_sub = p.add_subparsers(dest="vm_command", required=True)
    vm_sub.add_parser("start", help="start the machine now")
    vm_sub.add_parser("stop", help="stop the machine now")
    vm_sub.add_parser("status", help="show the machine state and the autostart setting")
    vm_auto = vm_sub.add_parser("autostart", help="start the machine automatically when needed")
    vm_auto.add_argument("state", choices=["on", "off"])
    p.set_defaults(func=cmd_vm)

    p = sub.add_parser("gui", help="launch the graphical client")
    p.set_defaults(func=cmd_gui)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except core.UsbipError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
