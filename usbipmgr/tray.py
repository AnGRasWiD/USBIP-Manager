"""System-tray icon (StatusNotifierItem) for the GTK4 app.

Implements ``org.kde.StatusNotifierItem`` and ``com.canonical.dbusmenu``
directly over DBus with Gio, so it works from a GTK4 process (no GTK3 /
AppIndicator bindings needed). On GNOME the *AppIndicator* shell extension
(``zorin-appindicator`` on Zorin) must be enabled for the icon to appear.

The context menu is rebuilt every time it is shown (``AboutToShow``) from a
provider callback, so it lists the currently attached devices (with a Detach
action) and the configured servers (with an Attach action).
"""

from __future__ import annotations

import os

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import GdkPixbuf, Gio, GLib  # noqa: E402

# The tray icon (a plug on a cable), white so it shows on the dark top bar.
_PLUG_SVG = b"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="128" height="128" viewBox="0 0 128 128">
  <g fill="#ffffff" stroke="#ffffff" stroke-width="12" stroke-linecap="round">
    <line x1="14" y1="64" x2="40" y2="64" stroke-width="12"/>
  </g>
  <g fill="#ffffff">
    <rect x="34" y="42" width="52" height="44" rx="13"/>
    <rect x="86" y="52" width="30" height="24" rx="5"/>
  </g>
  <g fill="#2a4fd0">
    <rect x="92" y="58" width="18" height="4" rx="2"/>
    <rect x="92" y="66" width="18" height="4" rx="2"/>
  </g>
</svg>
"""

_SNI_XML = """
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="IconPixmap" type="a(iiay)" access="read"/>
    <property name="ToolTip" type="(sa(iiay)ss)" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <method name="Activate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="ContextMenu">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="Scroll">
      <arg name="delta" type="i" direction="in"/>
      <arg name="orientation" type="s" direction="in"/>
    </method>
    <signal name="NewIcon"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
    <signal name="NewTitle"/>
  </interface>
</node>
"""

_MENU_XML = """
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg name="parentId" type="i" direction="in"/>
      <arg name="recursionDepth" type="i" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="revision" type="u" direction="out"/>
      <arg name="layout" type="(ia{sv}av)" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="propertyNames" type="as" direction="in"/>
      <arg name="properties" type="a(ia{sv})" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg name="id" type="i" direction="in"/>
      <arg name="name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="Event">
      <arg name="id" type="i" direction="in"/>
      <arg name="eventId" type="s" direction="in"/>
      <arg name="data" type="v" direction="in"/>
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg name="events" type="a(isvu)" direction="in"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg name="id" type="i" direction="in"/>
      <arg name="needUpdate" type="b" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg name="ids" type="ai" direction="in"/>
      <arg name="updatesNeeded" type="ai" direction="out"/>
      <arg name="idErrors" type="ai" direction="out"/>
    </method>
    <signal name="LayoutUpdated">
      <arg name="revision" type="u"/>
      <arg name="parent" type="i"/>
    </signal>
    <signal name="ItemsPropertiesUpdated">
      <arg name="updatedProps" type="a(ia{sv})"/>
      <arg name="removedProps" type="a(ias)"/>
    </signal>
  </interface>
</node>
"""


def _pixmap_from_svg(size: int = 22):
    """Render the embedded plug SVG to an SNI IconPixmap (ARGB32)."""
    try:
        data = GLib.Bytes.new(_PLUG_SVG)
        stream = Gio.MemoryInputStream.new_from_bytes(data)
        pb = GdkPixbuf.Pixbuf.new_from_stream_at_scale(stream, size, size, True, None)
        pb = pb.add_alpha(True, 0, 0, 0)
        width, height = pb.get_width(), pb.get_height()
        channels = pb.get_n_channels()
        stride = pb.get_rowstride()
        pixels = pb.get_pixels()
        argb = bytearray()
        for y in range(height):
            for x in range(width):
                i = y * stride + x * channels
                r, g, b = pixels[i], pixels[i + 1], pixels[i + 2]
                a = pixels[i + 3] if channels == 4 else 255
                argb += bytes((a, r, g, b))
        return [(width, height, bytes(argb))]
    except GLib.Error:
        return []


def _variant_item(iid: int, label: str | None = None, kind: str | None = None,
                  enabled: bool = True) -> GLib.Variant:
    props: dict = {
        "enabled": GLib.Variant("b", enabled),
        "visible": GLib.Variant("b", True),
    }
    if label is not None:
        props["label"] = GLib.Variant("s", label)
    if kind is not None:
        props["type"] = GLib.Variant("s", kind)
    return GLib.Variant("(ia{sv}av)", (iid, props, GLib.Variant("av", [])))


class Tray:
    """A StatusNotifierItem shown in the desktop's top bar / tray."""

    def __init__(self, on_open, on_quit, menu_provider=None,
                 title: str = "USBIP Manager",
                 icon_name: str = "usbipmgr-symbolic"):
        self.on_open = on_open
        self.on_quit = on_quit
        self.menu_provider = menu_provider
        self.title = title
        self.icon_name = icon_name
        self.pixmap = _pixmap_from_svg()
        self.bus = None
        self.reg_sni = None
        self.reg_menu = None
        self.name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self._items: list[tuple[int, str, str, object]] = []
        self._revision = 1
        try:
            self.bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        except GLib.Error:
            return
        try:
            sni = Gio.DBusNodeInfo.new_for_xml(_SNI_XML).interfaces[0]
            menu = Gio.DBusNodeInfo.new_for_xml(_MENU_XML).interfaces[0]
            self.reg_sni = self.bus.register_object("/StatusNotifierItem", sni, self._sni_call, self._sni_get, None)
            self.reg_menu = self.bus.register_object("/MenuBar", menu, self._menu_call, self._menu_get, None)
            Gio.bus_own_name_on_connection(self.bus, self.name, Gio.BusNameOwnerFlags.NONE, None, None)
            self._register_with_watcher()
        except GLib.Error:
            pass

    def _register_with_watcher(self) -> None:
        try:
            self.bus.call_sync(
                "org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher",
                "org.kde.StatusNotifierWatcher", "RegisterStatusNotifierItem",
                GLib.Variant("(s)", (self.name,)), None, Gio.DBusCallFlags.NONE, -1, None,
            )
        except GLib.Error:
            pass  # no watcher (AppIndicator extension disabled) - nothing to do

    def refresh(self) -> None:
        """Tell the host the menu changed (e.g. after attach/detach)."""
        if self.bus is None:
            return
        self._revision += 1
        try:
            self.bus.emit_signal(None, "/MenuBar", "com.canonical.dbusmenu", "LayoutUpdated",
                                 GLib.Variant("(ui)", (self._revision, 0)))
        except GLib.Error:
            pass

    # -- org.kde.StatusNotifierItem ------------------------------------------
    def _sni_get(self, _conn, _sender, _path, _iface, prop):
        if prop == "Category":
            return GLib.Variant("s", "ApplicationStatus")
        if prop == "Id":
            return GLib.Variant("s", "usbipmgr")
        if prop == "Title":
            return GLib.Variant("s", self.title)
        if prop == "Status":
            return GLib.Variant("s", "Active")
        if prop == "IconName":
            return GLib.Variant("s", self.icon_name)
        if prop == "IconPixmap":
            return GLib.Variant("a(iiay)", self.pixmap)
        if prop == "ToolTip":
            return GLib.Variant("(sa(iiay)ss)", (self.title, [], self.title, ""))
        if prop == "ItemIsMenu":
            return GLib.Variant("b", False)
        if prop == "Menu":
            return GLib.Variant("o", "/MenuBar")
        return None

    def _sni_call(self, _conn, _sender, _path, _iface, method, _params, invocation):
        if method in ("Activate", "SecondaryActivate"):
            GLib.idle_add(self.on_open)
        invocation.return_value(None)

    # -- com.canonical.dbusmenu ----------------------------------------------
    def _menu_get(self, _conn, _sender, _path, _iface, prop):
        if prop == "Version":
            return GLib.Variant("u", 3)
        if prop == "TextDirection":
            return GLib.Variant("s", "ltr")
        if prop == "Status":
            return GLib.Variant("s", "normal")
        if prop == "IconThemePath":
            return GLib.Variant("as", [])
        return None

    def _rebuild(self) -> None:
        """Recompute the menu items from the provider callback."""
        entries = []
        if self.menu_provider is not None:
            try:
                entries = self.menu_provider() or []
            except Exception:  # noqa: BLE001 - never break the menu
                entries = []
        items: list[tuple[int, str, str, object]] = []
        iid = 1
        for entry in entries:
            if entry.get("separator"):
                items.append((iid, "", "separator", None))
            else:
                items.append((iid, entry.get("label", ""), "item", entry.get("callback")))
            iid += 1
        items.append((iid, "", "separator", None)); iid += 1
        items.append((iid, "Open USBIP Manager", "item", self.on_open)); iid += 1
        items.append((iid, "Quit", "item", self.on_quit)); iid += 1
        self._items = items

    def _menu_call(self, _conn, _sender, _path, _iface, method, params, invocation):
        if method == "GetLayout":
            if not self._items:
                self._rebuild()
            children = [
                _variant_item(iid, label=(label or None), kind=(kind if kind == "separator" else None))
                for (iid, label, kind, _cb) in self._items
            ]
            layout = GLib.Variant("(ia{sv}av)", (0, {}, children))
            invocation.return_value(GLib.Variant.new_tuple(GLib.Variant("u", self._revision), layout))
        elif method == "GetGroupProperties":
            invocation.return_value(GLib.Variant.new_tuple(GLib.Variant("a(ia{sv})", [])))
        elif method == "GetProperty":
            invocation.return_value(GLib.Variant.new_tuple(GLib.Variant("v", GLib.Variant("s", ""))))
        elif method == "Event":
            iid = params[0] if len(params) > 0 else 0
            event = params[1] if len(params) > 1 else ""
            if event == "clicked":
                for (item_id, _label, kind, cb) in self._items:
                    if item_id == iid and kind == "item" and cb is not None:
                        GLib.idle_add(cb)
                        break
            invocation.return_value(None)
        elif method == "EventGroup":
            invocation.return_value(GLib.Variant.new_tuple(GLib.Variant("ai", [])))
        elif method == "AboutToShow":
            self._rebuild()
            invocation.return_value(GLib.Variant.new_tuple(GLib.Variant("b", True)))
        elif method == "AboutToShowGroup":
            self._rebuild()
            invocation.return_value(GLib.Variant.new_tuple(GLib.Variant("ai", []), GLib.Variant("ai", [])))
        else:
            invocation.return_value(None)
