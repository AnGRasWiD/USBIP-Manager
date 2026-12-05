"""macOS menu bar icon (NSStatusItem) for the GTK4 app.

Uses PyObjC (``AppKit``); the installer adds it on macOS when possible
(``pip install --user pyobjc-framework-Cocoa``). Without PyObjC the app still
works - there is simply no menu bar icon. The menu is rebuilt every time it is
shown, from the same provider the Linux tray uses.
"""

from __future__ import annotations

import os

from gi.repository import GLib

import AppKit
from AppKit import (
    NSMenu,
    NSMenuItem,
    NSObject,
    NSStatusBar,
    NSVariableStatusItemLength,
)

_ICON_FILE = "usbipmgr-menubar.png"


def _icon_path() -> str | None:
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = (
        os.path.join(here, _ICON_FILE),  # installed next to the code
        os.path.join(here, "..", "data", "icons", _ICON_FILE),  # running from the repo
    )
    for path in candidates:
        if os.path.exists(path):
            return os.path.abspath(path)
    return None


class _Target(NSObject):
    """Objective-C target shared by every menu item."""

    def initWithOwner_(self, owner):
        self = self.init()
        if self is None:
            return None
        self._owner = owner
        return self

    def menuAction_(self, sender):
        self._owner._activate(int(sender.tag()))


class _MenuDelegate(NSObject):
    """Rebuilds the menu each time it is about to be shown."""

    def initWithOwner_(self, owner):
        self = self.init()
        if self is None:
            return None
        self._owner = owner
        return self

    def menuNeedsUpdate_(self, menu):
        self._owner._rebuild(menu)


class TrayMac:
    """A plug icon in the macOS menu bar (server list / Open / Quit)."""

    def __init__(self, on_open, on_quit, menu_provider=None,
                 title: str = "USBIP Manager"):
        self.on_open = on_open
        self.on_quit = on_quit
        self.menu_provider = menu_provider
        self.title = title
        self._callbacks: dict[int, object] = {}
        self._target = _Target.alloc().initWithOwner_(self)
        self._delegate = _MenuDelegate.alloc().initWithOwner_(self)
        self._status = NSStatusBar.systemStatusBar().statusItemWithLength_(NSVariableStatusItemLength)
        button = self._status.button()
        image = self._load_icon()
        if image is not None:
            button.setImage_(image)
        else:
            button.setTitle_("\U0001F50C")  # a plug, if the icon file is missing
        button.setToolTip_(title)
        self._menu = NSMenu.alloc().init()
        self._menu.setDelegate_(self._delegate)
        self._status.setMenu_(self._menu)

    # ------------------------------------------------------------------ icon
    def _load_icon(self):
        path = _icon_path()
        if path is None:
            return None
        image = AppKit.NSImage.alloc().initWithContentsOfFile_(path)
        if image is None:
            return None
        image.setSize_((22.0, 22.0))  # menu bar height; template = adapts to the bar
        image.setTemplate_(True)
        return image

    # ------------------------------------------------------------------ menu
    def refresh(self) -> None:
        """The menu is rebuilt whenever it opens - nothing to do."""

    def _rebuild(self, menu) -> None:
        menu.removeAllItems()
        self._callbacks.clear()
        entries = []
        if self.menu_provider is not None:
            try:
                entries = self.menu_provider() or []
            except Exception:  # noqa: BLE001 - never break the menu
                entries = []
        index = 0
        for entry in entries:
            if entry.get("separator"):
                menu.addItem_(NSMenuItem.separatorItem())
                continue
            item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                entry.get("label", ""), b"menuAction:", b""
            )
            item.setTarget_(self._target)
            item.setTag_(index)
            callback = entry.get("callback")
            if callback is None:
                item.setEnabled_(False)
            else:
                self._callbacks[index] = callback
            menu.addItem_(item)
            index += 1
        menu.addItem_(NSMenuItem.separatorItem())
        for label, callback in (("Open USBIP Manager", self.on_open), ("Quit", self.on_quit)):
            item = NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(label, b"menuAction:", b"")
            item.setTarget_(self._target)
            item.setTag_(index)
            self._callbacks[index] = callback
            menu.addItem_(item)
            index += 1

    def _activate(self, tag: int) -> None:
        callback = self._callbacks.get(tag)
        if callback is not None:
            GLib.idle_add(callback)
