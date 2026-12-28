"""Pictures of this computer's monitors.

Wayland lets only the desktop itself look at the screen, so the picture comes from the desktop's screenshot
service (the "portal"). It is one large picture of all monitors, which is cut up here."""
import logging
import os
import uuid

import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib
from PIL import Image

from . import APP_ID, ShotError

log = logging.getLogger("allshot")
PORTAL, PORTAL_PATH = "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop"
TURNED = (1, 3, 5, 7)


def _bus():
    """A connection of our own, so that waiting for an answer does not depend on the window."""
    address = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
    return Gio.DBusConnection.new_for_address_sync(
        address, Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION, None, None)


def from_mutter(state):
    """Monitors from the answer of GNOME's DisplayConfig.GetCurrentState."""
    _serial, physical, logical, props = state
    modes, names = {}, {}
    for (plug, _vendor, _product, _serial_no), mode_list, about in physical:
        names[plug] = about.get("display-name", "")
        for mode in mode_list:
            if mode[6].get("is-current"):
                modes[plug] = (mode[1], mode[2])
    found = []
    for x, y, scale, transform, primary, plugs, _about in logical:
        plug = next((p[0] for p in plugs if p[0] in modes), None)
        if not plug:
            continue
        w, h = modes[plug]
        if transform in TURNED:
            w, h = h, w
        by_scale = scale if props.get("layout-mode", 1) == 1 else 1
        found.append(dict(id=plug, name=names[plug] or plug, x=x, y=y, w=round(w / by_scale), h=round(h / by_scale),
                          pixels=(w, h), primary=primary))
    return sorted(found, key=lambda m: (m["x"], m["y"]))


def _from_gdk():
    """For desktops other than GNOME."""
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk
    display = Gdk.Display.get_default() or Gdk.Display.open(os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY"))
    if not display:
        return []
    found = []
    for i, m in enumerate(display.get_monitors()):
        g, plug = m.get_geometry(), m.get_connector() or f"screen-{i + 1}"
        found.append(dict(id=plug, name=m.get_description() or plug, x=g.x, y=g.y, w=g.width, h=g.height,
                          pixels=(round(g.width * m.get_scale()), round(g.height * m.get_scale())), primary=i == 0))
    return sorted(found, key=lambda m: (m["x"], m["y"]))


def monitors():
    """[dict(id, name, x, y, w, h, pixels, primary)] from left to right. x, y, w and h are in the desktop's own units."""
    try:
        bus = _bus()
        state = bus.call_sync("org.gnome.Mutter.DisplayConfig", "/org/gnome/Mutter/DisplayConfig", "org.gnome.Mutter.DisplayConfig",
                              "GetCurrentState", None, None, Gio.DBusCallFlags.NONE, 5000, None)
        bus.close_sync(None)
        return from_mutter(state.unpack())
    except GLib.Error:
        return _from_gdk()


def allowed():
    """True or False as the user decided, or None if they were not asked yet."""
    try:
        bus = _bus()
        answer = bus.call_sync("org.freedesktop.impl.portal.PermissionStore", "/org/freedesktop/impl/portal/PermissionStore",
                                   "org.freedesktop.impl.portal.PermissionStore", "GetPermission",
                                   GLib.Variant("(sss)", ("screenshot", "screenshot", APP_ID)), None,
                                   Gio.DBusCallFlags.NONE, 5000, None).unpack()
        bus.close_sync(None)
        return {"yes": True, "no": False}.get((answer[0] or [""])[0])
    except GLib.Error:
        return None


def ask():
    """Let the desktop ask the user, if that has not happened. GNOME does so only while our own window is in front."""
    if allowed() is None:
        os.unlink(_portal_picture(300))


def _portal_picture(timeout):
    """The path of a file with the whole desktop."""
    context = GLib.MainContext.new()
    context.push_thread_default()
    try:
        bus = _bus()
        loop, answer = GLib.MainLoop.new(context, False), []
        try:        # so that the permission is asked for All Shot by name, and remembered for it alone
            bus.call_sync(PORTAL, PORTAL_PATH, "org.freedesktop.host.portal.Registry", "Register",
                          GLib.Variant("(sa{sv})", (APP_ID, {})), None, Gio.DBusCallFlags.NONE, 10000, None)
        except GLib.Error as e:
            log.info("The desktop does not know All Shot by name: %s", e.message)
        token = "allshot" + uuid.uuid4().hex
        path = f"{PORTAL_PATH}/request/{bus.get_unique_name()[1:].replace('.', '_')}/{token}"

        def on_answer(_bus, _sender, _path, _iface, _signal, params):
            answer.append(params.unpack())
            loop.quit()
        bus.signal_subscribe(PORTAL, "org.freedesktop.portal.Request", "Response", path, None,
                             Gio.DBusSignalFlags.NO_MATCH_RULE, on_answer)
        bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "AddMatch",
                      GLib.Variant("(s)", (f"type='signal',interface='org.freedesktop.portal.Request',path='{path}'",)),
                      None, Gio.DBusCallFlags.NONE, 5000, None)
        bus.call_sync(PORTAL, PORTAL_PATH, "org.freedesktop.portal.Screenshot", "Screenshot",
                      GLib.Variant("(sa{sv})", ("", {"handle_token": GLib.Variant("s", token),
                                                     "interactive": GLib.Variant("b", False)})),
                      None, Gio.DBusCallFlags.NONE, int(timeout * 1000), None)      # returns after the user has allowed it
        timer = GLib.timeout_source_new(int(timeout * 1000))
        timer.set_callback(lambda *_: loop.quit())
        timer.attach(context)
        loop.run()
        timer.destroy()
        bus.close_sync(None)
    except GLib.Error as e:
        raise ShotError(f"The desktop's screenshot service did not answer: {e.message}") from e
    finally:
        context.pop_thread_default()
    if not answer:
        raise ShotError("The desktop did not hand over a picture of the monitors in time.")
    code, results = answer[0]
    if code or not results.get("uri"):
        if allowed() is None:
            raise ShotError("Ubuntu has not been asked yet if All Shot may take pictures of the monitors. "
                            "Open All Shot, take a picture there once, and choose Allow.")
        raise ShotError("Ubuntu does not allow All Shot to take pictures of the monitors. Allow it in "
                        "Settings > Apps > All Shot, and try again.")
    return GLib.filename_from_uri(results["uri"])[0]


def cut(picture, found):
    """[(monitor, its own picture)] out of the picture of the whole desktop."""
    left, top = min(m["x"] for m in found), min(m["y"] for m in found)
    wide, high = max(m["x"] + m["w"] for m in found) - left, max(m["y"] + m["h"] for m in found) - top
    fx, fy = picture.width / wide, picture.height / high
    if abs(fx - fy) > 0.02 * fx:        # the layout is not what we think it is: better one picture than wrong ones
        return [(dict(id="all", name="All monitors", pixels=picture.size), picture)]
    out = []
    for m in found:
        x, y = round((m["x"] - left) * fx), round((m["y"] - top) * fy)
        part = picture.crop((x, y, min(x + round(m["w"] * fx), picture.width), min(y + round(m["h"] * fy), picture.height)))
        if part.size != m["pixels"]:    # monitors with different scaling: back to this one's own pixels
            part = part.resize(m["pixels"], Image.Resampling.LANCZOS)
        out.append((m, part))
    return out


def shoot(timeout=30):
    """[(monitor, picture)]. ask() comes first."""
    found = monitors()
    path = _portal_picture(timeout)
    try:
        with Image.open(path) as f:
            picture = f.convert("RGB")
    finally:
        try:
            os.unlink(path)             # the desktop put it in the Pictures folder, for us
        except OSError:
            pass
    return cut(picture, found) if found else [(dict(id="all", name="All monitors", pixels=picture.size), picture)]
