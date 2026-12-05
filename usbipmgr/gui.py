"""Graphical USB/IP client (GTK4).

Launched as ``usbipmgr-gui`` or ``usbipmgr gui``.
"""

from __future__ import annotations

import os
import sys
import threading

# The interface is English-only: keep GTK's own strings (e.g. the About
# dialog's tabs) from following the system language.
os.environ["LC_ALL"] = "en_US.UTF-8"
os.environ["LANG"] = "en_US.UTF-8"
os.environ["LANGUAGE"] = "en"

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import __app_id__, __app_name__, __version__, core  # noqa: E402


def _idle(func, *args):
    """Run a function on the GTK thread (safe from other threads)."""
    GLib.idle_add(func, *args)


def _in_thread(work, on_done):
    """Run ``work()`` in the background, pass the result to ``on_done(result, error)``."""

    def runner():
        try:
            result, error = work(), None
        except Exception as exc:  # noqa: BLE001 - surface the error in the UI
            result, error = None, exc
        _idle(on_done, result, error)

    threading.Thread(target=runner, daemon=True).start()


def _dot(online: bool | None, attached: bool = False) -> str:
    if attached:
        return "<span foreground='#3584e4'>\u25cf</span>"  # blue = attached
    if online is True:
        return "<span foreground='#2ec27e'>\u25cf</span>"  # green = online
    if online is False:
        return "<span foreground='#e01b24'>\u25cf</span>"  # red = offline
    return "<span foreground='#9a9996'>\u25cf</span>"  # grey = unknown


class MainWindow(Gtk.ApplicationWindow):
    def __init__(self, app: Gtk.Application):
        super().__init__(application=app, title=__app_name__)
        self.set_default_size(820, 520)
        self.selected: dict | None = None
        self._rows: dict[str, Gtk.ListBoxRow] = {}
        self._gen = 0

        header = Gtk.HeaderBar()
        header.set_title_widget(Gtk.Label(label=__app_name__))
        self.set_titlebar(header)

        add_btn = Gtk.Button.new_from_icon_name("list-add-symbolic")
        add_btn.set_tooltip_text("Add server")
        add_btn.connect("clicked", self.on_add)
        header.pack_start(add_btn)

        refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh_btn.set_tooltip_text("Refresh")
        refresh_btn.connect("clicked", lambda *_: self.refresh_all())
        header.pack_start(refresh_btn)

        menu = Gio.Menu()
        menu.append("Refresh", "app.refresh")
        menu.append("About", "app.about")
        menu.append("Quit", "app.quit")
        menu_btn = Gtk.MenuButton()
        menu_btn.set_icon_name("open-menu-symbolic")
        menu_btn.set_menu_model(menu)
        header.pack_end(menu_btn)

        for name, cb in (
            ("refresh", lambda *_: self.refresh_all()),
            ("about", lambda *_: self.show_about()),
            ("quit", lambda *_: app.quit()),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", cb)
            app.add_action(action)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.set_child(root)

        paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL)
        paned.set_position(300)
        paned.set_vexpand(True)
        root.append(paned)

        # --- server list ---
        self.server_list = Gtk.ListBox()
        self.server_list.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self.server_list.connect("row-selected", self.on_server_selected)
        self.server_list.connect("row-activated", self.on_row_activated)
        scroll = Gtk.ScrolledWindow()
        scroll.set_child(self.server_list)
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        paned.set_start_child(scroll)

        # --- details panel ---
        detail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        detail.set_margin_top(12)
        detail.set_margin_bottom(12)
        detail.set_margin_start(12)
        detail.set_margin_end(12)
        paned.set_end_child(detail)

        self.title_label = Gtk.Label(xalign=0)
        self.title_label.add_css_class("title-2")
        self.host_label = Gtk.Label(xalign=0)
        self.host_label.add_css_class("dim-label")
        for label in (self.title_label, self.host_label):
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_max_width_chars(1)
        self.status_label = Gtk.Label(xalign=0)
        self.status_label.set_wrap(True)
        detail.append(self.title_label)
        detail.append(self.host_label)
        detail.append(self.status_label)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.refresh_detail_btn = Gtk.Button(label="Refresh")
        self.refresh_detail_btn.connect("clicked", lambda *_: self.refresh_detail())
        self.disconnect_btn = Gtk.Button(label="Disconnect")
        self.disconnect_btn.connect("clicked", lambda *_: self.on_disconnect_all())
        self.remove_btn = Gtk.Button(label="Remove server")
        self.remove_btn.connect("clicked", lambda *_: self.on_remove())
        actions.append(self.refresh_detail_btn)
        actions.append(self.disconnect_btn)
        actions.append(self.remove_btn)
        self.actions_box = actions
        detail.append(actions)

        detail.append(Gtk.Separator())
        detail.append(Gtk.Label(label="Devices on the server", xalign=0))

        self.device_list = Gtk.ListBox()
        self.device_list.set_selection_mode(Gtk.SelectionMode.NONE)
        dev_scroll = Gtk.ScrolledWindow()
        dev_scroll.set_child(self.device_list)
        dev_scroll.set_vexpand(True)
        detail.append(dev_scroll)

        # --- status bar ---
        self.statusbar = Gtk.Label(xalign=0)
        self.statusbar.set_margin_top(4)
        self.statusbar.set_margin_bottom(4)
        self.statusbar.set_margin_start(12)
        self.statusbar.set_margin_end(12)
        self.statusbar.add_css_class("dim-label")
        self.statusbar.set_ellipsize(Pango.EllipsizeMode.END)
        self.statusbar.set_max_width_chars(1)
        root.append(Gtk.Separator())
        root.append(self.statusbar)

        # --- context menu for the server rows (right click) ---
        self._row_popover: Gtk.Popover | None = None

        self.reload_servers()

    # ------------------------------------------------------------------ list
    def set_status(self, text: str) -> None:
        self.statusbar.set_text(text)
        self.statusbar.set_tooltip_text(text)

    def show_error(self, message: str) -> None:
        ErrorDialog(self, message).present()

    def reload_servers(self, select: str | None = None) -> None:
        if self._row_popover is not None:
            self._row_popover.popdown()
        self._rows.clear()
        while (child := self.server_list.get_first_child()) is not None:
            self.server_list.remove(child)
        srv_list = core.servers()
        if not srv_list:
            row = Gtk.ListBoxRow()
            row.set_activatable(True)
            row.set_tooltip_text("Add a server")
            label = Gtk.Label(label="No servers.\nClick here to add one.", justify=Gtk.Justification.CENTER)
            label.set_margin_top(16)
            label.set_margin_bottom(16)
            row.set_child(label)
            self.server_list.append(row)
            self.show_empty_detail()
            return
        for srv in srv_list:
            self.server_list.append(self._make_server_row(srv))
        target = select or (self.selected or {}).get("name") or srv_list[0]["name"]
        for srv in srv_list:
            if srv["name"] == target:
                self.server_list.select_row(self._rows[srv["name"]])
                break

    def _make_server_row(self, srv: dict) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.set_margin_top(8)
        box.set_margin_bottom(8)
        box.set_margin_start(10)
        box.set_margin_end(10)
        dot = Gtk.Label(use_markup=True)
        dot.set_markup(_dot(None))
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        texts.set_hexpand(True)
        name = Gtk.Label(label=srv.get("name", ""), xalign=0)
        host = Gtk.Label(label=srv.get("host", ""), xalign=0)
        host.add_css_class("dim-label")
        for label in (name, host):
            label.set_ellipsize(Pango.EllipsizeMode.END)
            label.set_max_width_chars(1)
        texts.append(name)
        texts.append(host)
        box.append(dot)
        box.append(texts)
        row.set_child(box)
        row._dot = dot  # type: ignore[attr-defined]
        row._srv = srv  # type: ignore[attr-defined]
        gesture = Gtk.GestureClick()
        gesture.set_button(3)
        gesture.connect("pressed", self.on_server_right_click, row)
        row.add_controller(gesture)
        self._rows[srv["name"]] = row
        return row

    def on_server_selected(self, _listbox, row) -> None:
        if row is None or not hasattr(row, "_srv"):
            return
        self.selected = row._srv
        self.refresh_detail()

    def on_row_activated(self, _listbox, row) -> None:
        # The placeholder row ("No servers") also opens the add-server dialog.
        if row is not None and not hasattr(row, "_srv"):
            self.on_add(None)

    # ------------------------------------------------------- context menu
    def on_server_right_click(self, _gesture, _n_press, x, y, row) -> None:
        if not hasattr(row, "_srv"):
            return
        self.server_list.select_row(row)
        if self._row_popover is not None:
            self._row_popover.popdown()
        popover = Gtk.Popover()
        popover.set_parent(row)
        popover.set_has_arrow(False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        box.set_margin_start(6)
        box.set_margin_end(6)
        for label, callback in (("Refresh", self.on_menu_refresh),
                                ("Remove server", self.on_menu_remove)):
            button = Gtk.Button(label=label)
            button.add_css_class("flat")
            button.set_halign(Gtk.Align.FILL)
            button.connect("clicked", lambda _b, cb=callback: self._run_menu_action(cb))
            box.append(button)
        popover.set_child(box)
        rect = Gdk.Rectangle()
        rect.x, rect.y, rect.width, rect.height = int(x), int(y), 1, 1
        popover.set_pointing_to(rect)
        popover.connect("closed", self._on_row_popover_closed)
        self._row_popover = popover
        popover.popup()

    def _run_menu_action(self, callback) -> None:
        if self._row_popover is not None:
            self._row_popover.popdown()
        callback()

    def _on_row_popover_closed(self, popover) -> None:
        popover.unparent()
        if self._row_popover is popover:
            self._row_popover = None

    def on_menu_refresh(self, *_args) -> None:
        self.refresh_detail()

    def on_menu_remove(self, *_args) -> None:
        self.on_remove()

    def show_empty_detail(self) -> None:
        self.selected = None
        self.title_label.set_text("")
        self.host_label.set_text("")
        self.status_label.set_text("")
        self.actions_box.set_visible(False)
        self._clear_devices()

    # --------------------------------------------------------------- details
    def refresh_detail(self) -> None:
        srv = self.selected
        if srv is None:
            return
        self._gen += 1
        gen = self._gen
        self.actions_box.set_visible(True)
        self.title_label.set_text(srv.get("name", ""))
        self.host_label.set_text(srv.get("host", ""))
        self.status_label.set_text("Checking…")
        self._clear_devices()
        _in_thread(lambda: core.server_status(srv), lambda res, err: self._apply_status(srv, res, err, gen))

    def _apply_status(self, srv: dict, status: dict | None, error, gen: int) -> None:
        if gen != self._gen or self.selected is None:
            return  # stale result (e.g. after switching servers quickly)
        self._clear_devices()
        if error is not None:
            self.status_label.set_text(f"Error: {error}")
            return
        attached = {p.get("busid") for p in status["attached"]}
        attached_by_busid = {p.get("busid"): p for p in status["attached"]}
        if not status["online"]:
            self.status_label.set_text("Offline — server unreachable")
        elif attached:
            self.status_label.set_text(f"Connected · {len(attached)} device(s) attached")
        else:
            self.status_label.set_text(f"Online · {len(status['devices'])} device(s) visible")
        row = self._rows.get(srv["name"])
        if row is not None:
            row._dot.set_markup(_dot(status["online"], attached=bool(attached)))
        shown = set()
        for dev in status["devices"]:
            shown.add(dev["busid"])
            self.device_list.append(self._make_device_row(srv, dev, dev["busid"] in attached))
        # Attached devices are no longer exported by the server - still show them.
        for busid, port in attached_by_busid.items():
            if busid in shown:
                continue
            dev = {"busid": busid, "name": port.get("name") or "USB device", "id": port.get("id") or ""}
            self.device_list.append(self._make_device_row(srv, dev, True))
        if not status["devices"] and not attached:
            self._add_info_row("No exported devices")
        if status["error"]:
            self.status_label.set_text(self.status_label.get_text() + f"  ({status['error']})")

    def _clear_devices(self) -> None:
        while (child := self.device_list.get_first_child()) is not None:
            self.device_list.remove(child)

    def _add_info_row(self, text: str) -> None:
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        label = Gtk.Label(label=text, xalign=0)
        label.add_css_class("dim-label")
        label.set_margin_top(6)
        label.set_margin_bottom(6)
        row.set_child(label)
        self.device_list.append(row)

    def _make_device_row(self, srv: dict, dev: dict, connected: bool) -> Gtk.ListBoxRow:
        row = Gtk.ListBoxRow()
        row.set_activatable(False)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        box.set_margin_top(6)
        box.set_margin_bottom(6)
        box.set_margin_start(6)
        box.set_margin_end(6)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        texts.set_hexpand(True)
        name = Gtk.Label(label=dev["name"], xalign=0)
        info = Gtk.Label(label=f"{dev['busid']} · {dev['id']}", xalign=0)
        info.add_css_class("dim-label")
        for lbl in (name, info):
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            lbl.set_max_width_chars(1)
        texts.append(name)
        texts.append(info)
        button = Gtk.Button(label="Disconnect" if connected else "Connect")
        if connected:
            button.add_css_class("destructive-action")
        button.connect("clicked", lambda *_: self.on_toggle_device(srv, dev, connected, button))
        box.append(texts)
        box.append(button)
        row.set_child(box)
        return row

    # ----------------------------------------------------------------- actions
    def on_toggle_device(self, srv: dict, dev: dict, connected: bool, button: Gtk.Button) -> None:
        button.set_sensitive(False)
        if connected:
            port = next((p["port"] for p in core.attached_for(srv["host"]) if p.get("busid") == dev["busid"]), None)
            self.set_status(f"Detaching {dev['name']}…")
            _in_thread(lambda: core.detach(port), lambda res, err: self._after_toggle(srv, dev, err))
        else:
            self.set_status(f"Attaching {dev['name']}…")
            _in_thread(lambda: core.attach(srv["host"], dev["busid"],
                                           port=int(srv.get("port") or core.DEFAULT_PORT)),
                       lambda res, err: self._after_toggle(srv, dev, err))

    def _after_toggle(self, srv: dict, dev: dict, error) -> None:
        if error is not None:
            self.set_status(f"Error: {error}")
            self.show_error(str(error))
        else:
            self.set_status(f"Done: {dev['name']}")
        self.refresh_detail()

    def on_disconnect_all(self) -> None:
        srv = self.selected
        if srv is None:
            return
        self.set_status(f"Detaching devices from {srv['name']}…")
        _in_thread(lambda: core.detach_server(srv["host"]), lambda res, err: self._after_disconnect(srv, err))

    def _after_disconnect(self, srv: dict, error) -> None:
        if error is not None:
            self.set_status(f"Error: {error}")
            self.show_error(str(error))
        else:
            self.set_status(f"Detached devices from {srv['name']}")
        self.refresh_detail()

    def on_add(self, _btn) -> None:
        AddServerDialog(self, on_saved=self._after_add).present()

    def _after_add(self, name: str) -> None:
        self.reload_servers(select=name)
        self.set_status(f"Added {name}")

    def on_remove(self) -> None:
        srv = self.selected
        if srv is None:
            return
        ConfirmDialog(
            self,
            f"Remove server “{srv['name']}”?",
            on_confirm=lambda: self._remove_confirmed(srv),
        ).present()

    def _remove_confirmed(self, srv: dict) -> None:
        core.remove_server(srv["name"])
        self.selected = None
        self.reload_servers()
        self.set_status(f"Removed {srv['name']}")

    # ---------------------------------------------------------------- refresh
    def refresh_all(self) -> None:
        self.set_status("Refreshing…")
        _in_thread(self._refresh_work, self._after_refresh)

    def _refresh_work(self):
        servers = core.servers()
        attached_hosts = set()
        if servers:
            try:
                attached_hosts = {p.get("host") for p in core.attached() if p.get("host")}
            except core.UsbipError:
                pass
        results = [
            (srv, core.check_host(srv["host"], int(srv.get("port") or core.DEFAULT_PORT)))
            for srv in servers
        ]
        return attached_hosts, results

    def _after_refresh(self, result, error) -> None:
        if error is None and result is not None:
            attached_hosts, results = result
            for srv, online in results:
                row = self._rows.get(srv["name"])
                if row is not None:
                    row._dot.set_markup(_dot(online, attached=srv["host"] in attached_hosts))
        self.set_status("Ready")
        if self.selected is not None:
            self.refresh_detail()

    def show_about(self) -> None:
        about = Gtk.AboutDialog()
        about.set_transient_for(self)
        about.set_modal(True)
        about.set_program_name(__app_name__)
        about.set_version(__version__)
        about.set_comments("A tiny USB/IP client - attach printers and other USB devices over the network.")
        about.set_license_type(Gtk.License.CUSTOM)
        about.set_license("WTFPL - Do What The Fuck You Want To Public License.")
        about.present()


class AddServerDialog(Gtk.Window):
    def __init__(self, parent: Gtk.Window, on_saved):
        super().__init__(title="Add server", modal=True, transient_for=parent)
        self.on_saved = on_saved
        self.set_default_size(360, 220)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(14)
        box.set_margin_bottom(14)
        box.set_margin_start(14)
        box.set_margin_end(14)
        self.set_child(box)

        self.name_entry = self._field(box, "Name", "e.g. my-server")
        self.host_entry = self._field(box, "Host", "e.g. 192.168.1.10")
        self.busid_entry = self._field(box, "Busid (optional)", "e.g. 1-1.2.1")

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        buttons.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.close())
        save = Gtk.Button(label="Save")
        save.add_css_class("suggested-action")
        save.connect("clicked", lambda *_: self._save())
        buttons.append(cancel)
        buttons.append(save)
        box.append(buttons)

    def _field(self, box: Gtk.Box, label: str, placeholder: str) -> Gtk.Entry:
        box.append(Gtk.Label(label=label, xalign=0))
        entry = Gtk.Entry()
        entry.set_placeholder_text(placeholder)
        entry.connect("activate", lambda *_: self._save())
        box.append(entry)
        return entry

    def _save(self) -> None:
        name = self.name_entry.get_text().strip()
        host = self.host_entry.get_text().strip()
        busid = self.busid_entry.get_text().strip() or None
        if not name or not host:
            if not name:
                self.name_entry.add_css_class("error")
            if not host:
                self.host_entry.add_css_class("error")
            return
        core.add_server(name, host, busid=busid)
        self.on_saved(name)
        self.close()


class ErrorDialog(Gtk.Window):
    """Shows the full error text (no Gtk.AlertDialog, for GTK4 < 4.10)."""

    def __init__(self, parent: Gtk.Window, message: str):
        super().__init__(title="Error", modal=True, transient_for=parent)
        self.set_default_size(460, 170)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)
        self.set_child(box)

        label = Gtk.Label(label=message, wrap=True, xalign=0, selectable=True)
        label.set_max_width_chars(60)
        label.set_vexpand(True)
        label.set_valign(Gtk.Align.START)
        box.append(label)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        buttons.set_halign(Gtk.Align.END)
        ok = Gtk.Button(label="OK")
        ok.add_css_class("suggested-action")
        ok.connect("clicked", lambda *_: self.close())
        buttons.append(ok)
        box.append(buttons)


class ConfirmDialog(Gtk.Window):
    """A simple confirmation window (no Gtk.AlertDialog, for GTK4 < 4.10)."""

    def __init__(self, parent: Gtk.Window, message: str, on_confirm):
        super().__init__(title="Confirmation", modal=True, transient_for=parent)
        self.on_confirm = on_confirm

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)
        self.set_child(box)

        label = Gtk.Label(label=message)
        label.set_wrap(True)
        box.append(label)

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        buttons.set_halign(Gtk.Align.END)
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda *_: self.close())
        confirm = Gtk.Button(label="Remove")
        confirm.add_css_class("destructive-action")
        confirm.connect("clicked", lambda *_: self._confirm())
        buttons.append(cancel)
        buttons.append(confirm)
        box.append(buttons)

    def _confirm(self) -> None:
        self.on_confirm()
        self.close()


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=__app_id__, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.window: MainWindow | None = None
        self.tray = None

    def do_startup(self) -> None:
        Gtk.Application.do_startup(self)
        settings = Gtk.Settings.get_default()
        if settings is None:
            return
        if (hasattr(Gtk, "InterfaceColorScheme")
                and settings.find_property("gtk-interface-color-scheme") is not None):
            settings.set_property("gtk-interface-color-scheme", Gtk.InterfaceColorScheme.DARK)
        else:  # GTK < 4.20
            settings.set_property("gtk-application-prefer-dark-theme", True)

    def do_activate(self) -> None:
        if self.window is None:
            self.window = MainWindow(self)
            self.window.set_hide_on_close(True)  # closing hides it; the tray keeps it alive
            try:
                if sys.platform == "darwin":
                    from .tray_mac import TrayMac as TrayImpl
                else:
                    from .tray import Tray as TrayImpl
                self.tray = TrayImpl(on_open=self._present, on_quit=self.quit,
                                     menu_provider=self._tray_menu)
            except Exception:  # noqa: BLE001 - the tray icon is optional
                self.tray = None
            if core.IS_MACOS and core.lima_instance() is not None:
                threading.Thread(target=self._sync_vm_apps, daemon=True).start()
        self.window.present()

    def _sync_vm_apps(self) -> None:
        """Refresh the macOS icons for the programs installed in the VM."""
        try:
            core.sync_vm_apps()
        except Exception:  # noqa: BLE001 - best effort
            pass

    def _present(self) -> None:
        if self.window is not None:
            self.window.present()

    # -- tray menu: attached devices (Detach) + servers (Attach) -------------
    def _tray_menu(self) -> list[dict]:
        entries: list[dict] = []
        if core.IS_MACOS and core.macos_backend() is None:
            # No attach backend: server entries just show the window.
            for srv in core.servers():
                entries.append({"label": f"Show  {srv.get('name')}",
                                "callback": (lambda s=srv: self._tray_show(s))})
            if not entries:
                entries.append({"label": "No servers configured", "callback": None})
            return entries
        try:
            attached = core.attached()
        except core.UsbipError:
            attached = []
        for port in attached:
            label = f"Detach  {port.get('name') or 'device'}"
            entries.append({"label": label, "callback": (lambda p=port["port"]: self._tray_detach(p))})
        attached_hosts = {p.get("host") for p in attached}
        for srv in core.servers():
            if srv.get("host") in attached_hosts:
                continue
            entries.append({"label": f"Attach  {srv.get('name')}",
                            "callback": (lambda s=srv: self._tray_attach(s))})
        if not entries:
            entries.append({"label": "No servers configured", "callback": None})
        return entries

    def _tray_attach(self, srv: dict) -> None:
        def work() -> None:
            try:
                core.attach(srv["host"], core.resolve_busid(srv),
                            port=int(srv.get("port") or core.DEFAULT_PORT))
            except Exception:  # noqa: BLE001 - tray action, best effort
                pass
            if self.tray is not None:
                GLib.idle_add(self.tray.refresh)
        threading.Thread(target=work, daemon=True).start()

    def _tray_detach(self, port: str) -> None:
        def work() -> None:
            try:
                core.detach(port)
            except Exception:  # noqa: BLE001 - tray action, best effort
                pass
            if self.tray is not None:
                GLib.idle_add(self.tray.refresh)
        threading.Thread(target=work, daemon=True).start()

    def _tray_show(self, srv: dict) -> None:
        """macOS menu bar: open the window with the chosen server selected."""
        self._present()
        if self.window is not None:
            row = self.window._rows.get(srv.get("name"))
            if row is not None:
                self.window.server_list.select_row(row)


def main(argv: list[str] | None = None) -> int:
    app = App()
    return app.run(argv if argv is not None else sys.argv)


if __name__ == "__main__":
    raise SystemExit(main())
