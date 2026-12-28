"""This computer's Wi-Fi, through NetworkManager: networks in reach, passwords, and the connections that it remembers."""
import re
import uuid as uuids

import gi

from .debug import log

try:
    gi.require_version("NM", "1.0")
    from gi.repository import NM
except (ImportError, ValueError):               # without the package gir1.2-nm-1.0
    NM = None

OPEN, OWE, PSK, SAE, LOGIN, WEP = "open", "owe", "wpa-psk", "sae", "wpa-eap", "wep"
SAID = {OPEN: "open, not encrypted", OWE: "open, encrypted", PSK: "password (WPA2)", SAE: "password (WPA3)", LOGIN: "user name and password", WEP: "password (WEP, unsafe)"}


def name_of(ssid):
    return ssid.get_data().decode("utf-8", "replace") if ssid else ""


def kind_of(flags, wpa, rsn):
    """What a network asks for, from what its access point announces."""
    f = NM.__dict__["80211ApSecurityFlags"] if "80211ApSecurityFlags" in NM.__dict__ else getattr(NM, "80211ApSecurityFlags")
    both = int(wpa) | int(rsn)
    if both & int(f.KEY_MGMT_PSK):
        return PSK                              # also where WPA3 is offered beside it
    if both & int(f.KEY_MGMT_SAE):
        return SAE
    if both & int(f.KEY_MGMT_802_1X):
        return LOGIN
    if both & int(f.KEY_MGMT_OWE):
        return OWE
    return WEP if int(flags) & 1 else OPEN


def problem_with(kind, password, user="x"):
    """Why this cannot be a right password, or ""."""
    if kind == PSK and not (8 <= len(password.encode()) <= 63 or re.fullmatch(r"[0-9a-fA-F]{64}", password)):
        return "The password has 8 to 63 characters."
    if kind == LOGIN and not user:
        return "Type your user name."
    if kind in (SAE, LOGIN, WEP) and not password:
        return "Type the password."
    return ""


def settings(ssid, kind, password="", user="", hidden=False):
    """A new connection as NetworkManager wants it."""
    c = NM.SimpleConnection.new()
    c.add_setting(NM.SettingConnection(id=ssid, uuid=str(uuids.uuid4()), type="802-11-wireless", autoconnect=True))
    from gi.repository import GLib
    c.add_setting(NM.SettingWireless(ssid=GLib.Bytes.new(ssid.encode()), mode="infrastructure", hidden=hidden))
    if kind != OPEN:
        s = NM.SettingWirelessSecurity(key_mgmt="none" if kind == WEP else kind)
        if kind in (PSK, SAE):
            s.props.psk = password
        elif kind == WEP:
            s.set_wep_key(0, password)
        c.add_setting(s)
    if kind == LOGIN:
        x = NM.Setting8021x(identity=user, password=password, phase2_auth="mschapv2", system_ca_certs=True)
        x.add_eap_method("peap")
        c.add_setting(x)
    c.add_setting(NM.SettingIP4Config(method="auto"))
    c.add_setting(NM.SettingIP6Config(method="auto"))
    return c


class Wifi:
    """changed() is called whenever something is different."""

    def __init__(self, changed):
        """changed: called whenever something about the Wi-Fi changes. Without NetworkManager there is no client, and every list is empty."""
        self.changed, self.client, self.watched = changed, None, []
        if NM is None:
            return
        try:
            self.client = NM.Client.new(None)
        except Exception as e:                  # GLib.Error: NetworkManager does not run
            log.info("Wi-Fi: %s", e)
            return
        self.client.connect("notify::wireless-enabled", lambda *_: self.changed())
        self.client.connect("notify::connections", lambda *_: self.changed())
        for what in ("device-added", "device-removed"):
            self.client.connect(what, lambda *_: (self.watch(), self.changed()))
        self.watch()

    def watch(self):
        """Listen to every Wi-Fi card, also to one that is plugged in later. Each is listened to only once."""
        for d in self.cards():
            if d not in self.watched:
                self.watched.append(d)
                for what in ("notify::access-points", "notify::active-access-point", "notify::state"):
                    d.connect(what, lambda *_: self.changed())

    def cards(self):
        return [d for d in self.client.get_devices() if d.get_device_type() == NM.DeviceType.WIFI] if self.client else []

    @property
    def on(self):
        return bool(self.client and self.client.wireless_get_enabled())

    def turn(self, on):
        self.client.wireless_set_enabled(on)

    def known(self):
        """{network name: remembered connection}"""
        out = {}
        for c in self.client.get_connections() if self.client else ():
            s = c.get_setting_wireless()
            if s is not None and s.get_mode() in (None, "", "infrastructure"):
                out[name_of(s.get_ssid())] = c
        return out

    def networks(self, card):
        """[dict] of the networks in reach, the connected one first, then by signal, then the remembered ones out of reach."""
        now, known, out = card.get_active_access_point(), self.known(), {}
        for ap in card.get_access_points():
            name = name_of(ap.get_ssid())
            if not name:
                continue
            here = bool(now) and ap.get_path() == now.get_path()
            n = out.setdefault(name, dict(name=name, signal=0, kind=kind_of(ap.get_flags(), ap.get_wpa_flags(), ap.get_rsn_flags()), ap=ap, now=False, known=known.get(name)))
            n["now"] = n["now"] or here
            if ap.get_strength() > n["signal"]:
                n.update(signal=ap.get_strength(), ap=ap)
        for name, c in known.items():
            out.setdefault(name, dict(name=name, signal=0, kind="", ap=None, now=False, known=c))
        return sorted(out.values(), key=lambda n: (not n["now"], -n["signal"], n["name"].lower()))

    def about(self, card):
        """How the card is connected right now, in one line."""
        a = card.get_ip4_config()
        where = ", ".join(x.get_address() for x in a.get_addresses()) if a else ""
        s = card.get_state()
        if s == NM.DeviceState.ACTIVATED:
            return "Connected" + (f", this computer's address is {where}" if where else "")
        if NM.DeviceState.PREPARE <= s <= NM.DeviceState.SECONDARIES:
            return "Connecting…"
        if s == NM.DeviceState.FAILED:
            return "Could not connect. Is the password right?"
        if s in (NM.DeviceState.UNMANAGED, NM.DeviceState.UNAVAILABLE):
            return "Wi-Fi is off." if not self.on else "Not available. NetworkManager does not control this card."
        return "Not connected"

    # -- what the buttons do. done(error text or "") ---------------------------

    @staticmethod
    def _end(finish, done):
        """Returns the function that receives the end of an action. finish: the name of the method that gives the result. done: called with "", or
        with what went wrong."""
        def cb(obj, res, *_):
            try:
                getattr(obj, finish)(res)
                done("")
            except Exception as e:
                log.info("Wi-Fi: %s", e)
                done(getattr(e, "message", "") or str(e))
        return cb

    def scan(self, card):
        card.request_scan_async(None, self._end("request_scan_finish", lambda _e: None))

    def join(self, card, n, done, password="", user=""):
        """Connect to a network in reach. A remembered one needs no password."""
        ap = n["ap"].get_path() if n["ap"] is not None else None
        if n["known"] is not None and not password:
            self.client.activate_connection_async(n["known"], card, ap, None, self._end("activate_connection_finish", done))
            return
        c = settings(n["name"], n["kind"], password, user, hidden=n.get("hidden", False))
        old = n["known"]

        def made(error):
            if not error and old is not None:   # a new password replaces what was remembered
                old.delete_async(None, self._end("delete_finish", lambda _e: None))
            done(error)
        self.client.add_and_activate_connection_async(c, card, ap, None, self._end("add_and_activate_connection_finish", made))

    def leave(self, card, done):
        card.disconnect_async(None, self._end("disconnect_finish", done))

    def forget(self, n, done):
        n["known"].delete_async(None, self._end("delete_finish", done))

    @staticmethod
    def auto(n):
        return n["known"].get_setting_connection().get_autoconnect()

    def set_auto(self, n, on, done):
        n["known"].get_setting_connection().props.autoconnect = on
        n["known"].commit_changes_async(True, None, self._end("commit_changes_finish", done))
