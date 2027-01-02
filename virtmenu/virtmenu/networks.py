"""Networks for VMs, laid out like virt-manager's Connection Details: a list on the left, the chosen one next to it.

The same panel is on the page Virtual networks, on a VM's network card and on the network part of a new VM.
"""
import json
import os
import xml.etree.ElementTree as ET

from gi.repository import GLib, Gtk, Pango

from . import bridge, compare, core, gpu, net_change, patient, wifi
from .cards import ask_card, yes_or_cancel
from .distro import HOST
from .ui import BETWEEN, Form, Lines, Page, Table, OnOff, add_line, beside, button, label, pretty, row

MODES = [("nat", "NAT: internet through this computer"), ("isolated", "Isolated: only VMs and this computer"), ("bridge", "Bridge: join your home network"),
         ("route", "Routed: through routing"), ("open", "Open: routed, no firewall rules"), ("hostdev", "SR-IOV: part of a network card")]
KINDS = {"nat": "NAT", "route": "Routed", "open": "Open", "bridge": "Bridge", "hostdev": "SR-IOV pool"}
SIGNAL = ((75, "excellent"), (50, "good"), (30, "weak"), (1, "very weak"), (0, "out of reach"))


def is_wifi(dev):
    return os.path.isdir(f"/sys/class/net/{dev}/wireless") or os.path.exists(f"/sys/class/net/{dev}/phy80211")


# networks that a program made: what they are for
MADE_FOR = {gpu.LINK_NET: "Carries the pictures of graphics cards, and serves the helper and All Shot. It ends inside this computer.",
            "allshot": "All Shot had this network for itself before version 1.3. Now it shares virtmenu-picture with virtual-virtman, so a network that no VM uses any more can go."}
LINK_LOST = "The helper in each VM looks for this computer at its address, so {} Direct Access and All Shot's pictures from VMs stop working."


def other_bridges(nets=()):
    """Bridges that somebody made, without br0, which has an entry of its own, and without those of libvirt's networks.

    nets: libvirt's networks. A bridge belongs to one of them because libvirt says so, and not because of its name: All Shot called its own
    allshot0. As an entry of its own it could be changed behind libvirt's back."""
    taken = {n.get("bridge") for n in nets if n.get("bridge")}
    return [d for d in sorted(os.listdir("/sys/class/net")) if os.path.isdir(f"/sys/class/net/{d}/bridge") and not d.startswith("virbr") and d != bridge.NAME and d not in taken]


def cards():
    """[(name, state)] of this computer's own wired cards, and of what is built on them: bonds and VLANs. Wi-Fi has an entry of its own.

    A real card has a device behind it. The cables of VMs and containers have none."""
    out = []
    for d in sorted(os.listdir("/sys/class/net")):
        path = f"/sys/class/net/{d}"
        built = next((k for k in ("bond", "vlan") if f"DEVTYPE={k}" in gpu.read(f"{path}/uevent").split()), "")
        if is_wifi(d) or not built and (not os.path.exists(f"{path}/device") or gpu.read(f"{path}/type") != "1"):
            continue
        inside = master(d)
        out.append((d, f"{built or 'wired'}, " + (f"in {inside}" if inside else "on" if net_change.cable(d) else "no cable")))
    return out


def master(dev):
    """The bridge or bond that this device is plugged into, or ""."""
    path = f"/sys/class/net/{dev}/master"
    return os.path.basename(os.path.realpath(path)) if os.path.exists(path) else ""


class Rows(Gtk.Box):
    """The right side: like a page, but without scrolling on its own."""

    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN)

    def add_row(self, w, expand=False):
        self.pack_start(w, expand, expand, 0)
        return w

    def heading(self, text):
        return self.add_row(label(text, "section"))


class NetworkPanel(Gtk.Box):
    """use(choice): what "Use it" does, for a page that is about one VM. changed(): something was made or removed."""

    def __init__(self, app, uri, pick="", use=None, changed=None):
        """app: the window. uri: the computer. pick: the network to begin with. use: called to take a network for a VM, where that makes sense.
        changed: called after a change.

        It looks for changes every 2.5 seconds, since networks can also be changed outside of virtual-virtman."""
        super().__init__(spacing=18)
        self.app, self.uri, self.use, self.changed, self.alive, self.shape = app, uri, use, changed, True, None
        self.connect("destroy", lambda *_: setattr(self, "alive", False))
        lines = Lines(name="Networks")
        self.list = lines.list
        self.list.connect("row-selected", lambda _l, r: r and self.show(r.key))
        self.tools = {}
        for key, icon, tip, fn in (("add", "list-add-symbolic", "Create a network", lambda: self.pick("new")), ("start", "media-playback-start-symbolic", "Start this network", self.start),
                                   ("stop", "media-playback-stop-symbolic", "Stop this network", self.stop)):
            b = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
            b.set_tooltip_text(tip)
            b.get_accessible().set_name(tip)
            b.connect("clicked", lambda _b, fn=fn: fn())
            self.tools[key] = b
        left = beside(lines, *self.tools.values())
        left.set_valign(Gtk.Align.START)        # the frame ends below the last network, however long the page beside it is
        self.pack_start(left, False, False, 0)
        self.side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        self.pack_start(self.side, True, True, 0)
        self.now, self.wifi = "", None
        self.fill(pick)
        GLib.timeout_add(2500, patient.keep_on(self.look))

    # -- the list ----------------------------------------------------------

    def host(self):
        return self.app.hosts[self.uri]

    def items(self):
        """[(key, name, state)]"""
        d = self.app.data.get(self.uri)
        nets = d["nets"] if isinstance(d, dict) else []
        out = [(f"net:{n['name']}", n["name"], "active" if n["active"] else "stopped") for n in nets]
        if self.uri == gpu.URI:
            out.append(("br0", bridge.NAME, "bridge, on" if bridge.exists() else "bridge, not made yet"))
            out += [(f"dev:{b}", b, "bridge") for b in other_bridges(nets)]
            out += [(f"card:{d}", d, state) for d, state in cards()]
            out.append(("wifi", "Wi-Fi", "this computer"))
        return out

    def fill(self, pick=""):
        """Build the list anew and keep the chosen one, if it still exists."""
        self.shape = items = self.items()
        for r in self.list.get_children():
            self.list.remove(r)
        want = pick or self.now
        if want and want != "new" and want not in [k for k, *_ in items]:
            want = ""
        for key, name, state in items:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            top = label(name)
            top.set_line_wrap(False)
            top.set_ellipsize(Pango.EllipsizeMode.END)
            top.set_max_width_chars(18)
            top.set_width_chars(min(len(name), 12))         # beside a wide page, the list would otherwise shrink until no name can be read
            box.pack_start(top, False, False, 0)
            box.pack_start(label(state, "dim-label"), False, False, 0)
            add_line(self.list, box, opens=True).key = key
        self.list.show_all()
        self.pick(want or (items[0][0] if items else "new"))

    def pick(self, key):
        """Choose an entry as if it was clicked. A row that is chosen already sends no signal, so its page is then built directly."""
        at = next((r for r in self.list.get_children() if r.key == key), None)
        if at is None:
            self.list.unselect_all()
            self.show(key)
        elif self.list.get_selected_row() is at:
            self.show(key)
        else:
            self.list.select_row(at)

    def look(self):
        """Networks can also change outside of this window."""
        if not self.alive:
            return False
        if self.items() != self.shape and self.now != "new" and not self.now.startswith("edit:"):
            self.fill()
        return True

    def again(self, pick=""):
        """After a change: the list, and what the page around it offers."""
        def got(data):
            if self.alive:
                self.app.data[self.uri] = data
                self.fill(pick)
                if self.changed:
                    self.changed()
        self.app.bg(self.host().snapshot, got)

    # -- the right side ----------------------------------------------------

    def show(self, key):
        """Show one entry on the right side. key: what it is, such as net:default, dev:mybridge, card:eno1, br0, wifi or new. The buttons below the list count
        only for networks that can do it."""
        self.now = key
        for c in self.side.get_children():
            c.destroy()
        p = Rows()
        self.side.pack_start(p, True, True, 0)
        kind, _, name = key.partition(":")
        on = None
        if kind == "net":
            on = self.net(p, name)
        else:
            {"new": self.new, "br0": self.br0, "wifi": self.air, "dev": lambda p: self.other(p, name), "card": lambda p: self.card(p, name)}[kind](p)
        self.tools["start"].set_sensitive(on is False)
        self.tools["stop"].set_sensitive(on is True)
        self.side.show_all()

    # -- the same three buttons for every network --------------------------

    def acts(self, p, edit, restart, remove, *more, note=""):
        """Edit, Restart and Remove, in the same place for every network. They always work: where something can't be done, the click says why.
        note: what to know before using them."""
        p.add_row(row(button("Edit…", edit), button("Restart", restart), button("Remove", remove, "destructive-action"), *more))
        if note:
            p.add_row(label(note, "caution"))

    def explain(self, title, text):
        """A button's work where there is nothing to work on yet: it says what is missing."""
        return [lambda: self.app.message(title, text)] * 3

    def running_on(self, **source):
        """VMs that are on and plugged into this network or bridge."""
        out = []
        try:
            for d in self.host().open().listAllDomains(core.libvirt.VIR_CONNECT_LIST_DOMAINS_ACTIVE):
                if any(all(s.get(k) == v for k, v in source.items()) for s in ET.fromstring(d.XMLDesc(0)).findall("devices/interface/source")):
                    out.append(d.name())
        except core.libvirt.libvirtError:
            pass
        return sorted(out)

    def restart_net(self, name, old="", asked=False):
        """old: the definition from before an edit."""
        self.app.bg(lambda: self.running_on(network=name), lambda vms: self.alive and self.restart_now(name, vms, old, asked))

    def restart_now(self, name, vms, old, asked):
        """Ask and restart. vms: the running VMs on it. old: the definition before a change, which is put back when the new one does not start.
        asked: it follows a change that was just saved."""
        local = self.uri == gpu.URI
        text = (f"{', '.join(vms)} {'are' if len(vms) > 1 else 'is'} on it now. " + ("The connection stops for a moment, and virtual-virtman plugs it in again."
                if local else "The connection is gone until the VM is started again.")) if vms else "No VM that is on uses it now."
        if not self.app.ask(f"Restart the network {name}?" if not asked else f"Saved. Restart {name} now?", ("The new settings count after a restart. " if asked else "") + text, "Restart it"):
            self.again(f"net:{name}")
        elif vms and local:                     # putting the cables back needs root
            self.app.root_steps(f"Restarting {name}", [(["net-restart", name], old.encode() or None)], lambda _o: self.again(f"net:{name}"))
        else:
            self.app.do(f"Restarting {name}", lambda: net_change.restart(self.host().open(), name, old), lambda _r: self.again(f"net:{name}"))

    def fields(self, f, a):
        """The rows for one of libvirt's networks. a: what they say at first."""
        kind = f.combo("mode", "Type", MODES, a["mode"])
        f.entry("device", "Host device", a["device"], "Bridge or card name, such as br0 or enp3s0. Optional for NAT and routed.")
        for k, name, hint in (("ipv4", "IPv4", "This computer's address in it and the size, such as 192.168.100.1/24. Leave empty for none."), ("ipv6", "IPv6", "Example: fd00:abcd::1/64. Leave empty for none.")):
            f.entry(k, f"{name} network", a[k], hint)
            f.check(k + "_dhcp", f"Give out {name} addresses (DHCP)", a[k + "_dhcp"])
            f.entry(k + "_first", "First address", a[k + "_first"], "Leave both empty for the usual ones.")
            f.entry(k + "_last", "Last address", a[k + "_last"])
        f.entry("domain", "DNS domain", a["domain"])

        def changed(*_):
            inner = f["mode"] not in ("bridge", "hostdev")
            f.show_rows(inner, "ipv4", "ipv4_dhcp", "ipv6", "ipv6_dhcp", "domain")
            for k in ("ipv4", "ipv6"):
                f.show_rows(inner and f[k + "_dhcp"], k + "_first", k + "_last")
            f.show_rows(f["mode"] != "isolated", "device")
        kind.connect("changed", changed)
        for k in ("ipv4_dhcp", "ipv6_dhcp"):
            f.rows[k][1].connect("toggled", changed)
        here = self.now
        GLib.idle_add(lambda: self.alive and self.now == here and changed() and False)

    def edit_net(self, name):
        """The form for a network that libvirt has."""
        key = self.now

        def look():
            n = self.host().open().networkLookupByName(name)
            # a network that was only started and never saved has just the definition that it runs with. Saving makes it a lasting one
            return n.XMLDesc(core.libvirt.VIR_NETWORK_XML_INACTIVE if n.isPersistent() else 0)
        self.app.bg(look, lambda old: self.alive and self.now == key and self.edit_form(name, old))

    def edit_form(self, name, old):
        """The settings of one of libvirt's networks. old: its present definition. The change is shown side by side before it is saved, and it
        counts after a restart of the network, which is offered then."""
        p = self.fresh(f"edit:net:{name}")
        p.heading(f"Edit {name}")
        if name == gpu.LINK_NET:
            p.add_row(label("This network carries the pictures of graphics cards. " + LINK_LOST.format("with another address"), "caution"))
        f = p.add_row(Form())
        self.fields(f, net_change.facts(ET.fromstring(old)))

        def save():
            a = f.answers()
            if a["mode"] in ("bridge", "hostdev") and not a["device"]:
                self.app.message("Fill in the host device.")
                return
            try:
                new = net_change.edit(ET.fromstring(old), a)
            except core.HostError as e:
                self.app.message("That does not fit.", str(e))
                return
            before, after = (pretty(ET.tostring(x, encoding="unicode")) for x in (ET.fromstring(old), new))
            if before == after:
                self.app.say("Nothing was changed.")
                self.pick(f"net:{name}")
                return
            change = compare.Change(name, before, after, compare.check_xml, "xml", "The network's definition in libvirt.")
            if compare.review(self.app, "Save these changes?", "“Now” is what the network has. “After your approval” is what it gets, and you can still edit it.", [change], "Approve and save"):
                def save_it():
                    return self.host().open().networkDefineXML(change.text).isActive()

                def saved(on):
                    if on:
                        self.restart_net(name, old, asked=True)
                    else:
                        self.again(f"net:{name}")
                self.app.do("Saving", save_it, saved)
        p.add_row(row(button("Save", save, "suggested-action"), button("Cancel", lambda: self.pick(f"net:{name}"))))
        self.side.show_all()

    def fresh(self, key):
        """An empty right side for a form. The buttons under the list wait until it is closed."""
        self.now = key
        for c in self.side.get_children():
            c.destroy()
        for k in ("start", "stop"):
            self.tools[k].set_sensitive(False)
        p = Rows()
        self.side.pack_start(p, True, True, 0)
        return p

    def device_acts(self, p, dev, key):
        """Edit, Restart and Remove for a bridge or a card of this computer."""
        slot = p.add_row(Rows())

        def found(x):
            if self.alive and self.now == key and slot.get_parent():
                self.acts(slot, lambda: self.edit_dev(dev, key), lambda: self.restart_dev(dev, key), lambda: self.forget_card(dev, key) if key.startswith("card:") else self.remove_dev(dev, key),
                          note=net_change.lasting(dev, x["who"]) if x["who"] else "")
                slot.show_all()
        self.app.bg(lambda: net_change.look_up(dev), found)

    def about_drop(self, dev):
        vms = self.running_on(bridge=dev)
        own = bridge.default_route()[0] == dev
        return " ".join(x for x in (f"{', '.join(vms)} {'are' if len(vms) > 1 else 'is'} on it now, and virtual-virtman plugs {'them' if len(vms) > 1 else 'it'} in again." if vms else "",
                                    "This computer's own connection runs through it, so downloads and calls break off for a few seconds." if own else "") if x) or "Nothing uses it now."

    def restart_dev(self, dev, key):
        def told(what):
            if not self.alive:
                return
            if key.startswith("card:") and not net_change.cable(dev):
                self.app.message(f"{dev} has no cable.", "Plug one in, and it starts by itself.")
            elif self.app.ask(f"Restart {dev}?", what, "Restart it"):
                self.app.root_steps(f"Restarting {dev}", [(["dev-restart", dev], None)], lambda _o: self.again(key))
        self.app.bg(lambda: self.about_drop(dev), told)

    def edit_dev(self, dev, key, known=None):
        """The settings of a network card or bridge of this computer, or of a Wi-Fi network that it remembers (known: its entry in the list).

        A mistake here can cut the computer off, so the root tool puts the old settings back by itself when the network does not return. A
        network that is not connected now is only saved."""
        name = known["name"] if known else dev
        away = known is not None and not known["now"]       # remembered, but another network or none is connected
        wireless = key == "wifi"

        def look():
            x = dict(uuid=known["known"].get_uuid(), on=False, foreign=False) if away else net_change.look_up(dev)
            return x, net_change.settings(x["uuid"]) if away else net_change.current(dev, x), self.about_drop(dev) if x["on"] or x["who"] else "", not away and not x["on"] and key.startswith("card:") and net_change.joins()

        def got(result):
            x, old, drop, joins = result
            if not self.alive or self.now != key:
                return
            p = self.fresh(f"edit:{key}")
            p.heading(f"Edit {name}")
            if x["who"]:                        # nothing is saved here, so the change is made on the device as it runs
                p.add_row(label(net_change.lasting(dev, x["who"]), "caution"))
            elif x["foreign"]:
                p.add_row(label(f"{name} was made by hand or by a script. When you save, {HOST}'s NetworkManager looks after it from then on. If a script makes it at every start, change the "
                                "script as well.", "caution"))
            if joins:
                p.add_row(label(f"As it is, {name} becomes part of {bridge.NAME} when you plug a cable in. With settings of its own it no longer does.", "caution"))
            f = p.add_row(Form())
            f.combo("method", "IPv4 address", [("auto", "Automatic, from the router (DHCP)"), ("manual", "Set by hand"), ("disabled", "None: only VMs use it" if not key.startswith("card:") and not wireless else "None")], old["method"])
            f.entry("address", "Address", old["address"], "With the size of the network, such as 192.168.1.20/24.")
            f.entry("gateway", "Gateway", old["gateway"], "The address of your router.")
            f.entry("dns", "DNS servers", old["dns"], "Leave empty for what the router says. Put commas between several.")
            f.combo("ipv6", "IPv6", [("auto", "Automatic"), ("disabled", "Off")], old["ipv6"])
            # NetworkManager doesn't start what it only watched, so without this a bridge made by hand would be gone after the next start
            if "auto" in old:
                f.check("auto", "Connect to it by itself when it is in reach" if wireless else "Start it with the computer", x["foreign"] or old["auto"] != "no")
            if "stp" in old:
                f.check("stp", "Spanning tree (STP)", old["stp"] == "yes", "Only needed when bridges form a ring. It makes VMs wait half a minute for their network.")

            def changed(*_):
                f.show_rows(f["method"] == "manual", "address", "gateway")
            f.rows["method"][1].connect("changed", changed)
            p.add_row(label("If the network does not come back within 45 seconds, the old settings are put back by themselves." if x["on"] or x["who"] else
                            f"{name} is not connected now. The settings count from the next time that it is.", "dim-label"))

            def save():
                a = {k: ("yes" if v else "no") if isinstance(v, bool) else v for k, v in f.answers().items()}
                if a["method"] != "manual":
                    a.update(address="", gateway="")
                bad = net_change.problem(a)
                if bad:
                    self.app.message("That does not fit.", bad)
                    return
                new = {k: a[k] for k in old}
                if new == old:
                    self.app.say("Nothing was changed.")
                    self.pick(key)
                    return
                if known and dict(new, auto="") == dict(old, auto=""):
                    # NetworkManager lets the person change this without a password, and it needs no restart
                    self.pick(key)
                    self.wifi.set_auto(known, new["auto"] == "yes", self.told("Saved"))
                    return
                shown = compare.Change(f"Connection {name}", net_change.as_text(old), net_change.as_text(new), about="The device as it runs now." if x["who"] else "The connection in NetworkManager.", fixed=True)
                if x["on"] or x["who"]:
                    if compare.review(self.app, "Save these changes and restart it?", drop, [shown], "Approve and restart"):
                        self.app.root_steps(f"Changing {name}", [(["dev-restart", dev], json.dumps(new).encode())], lambda _o: self.again(key))
                elif compare.review(self.app, "Save these changes?", f"{name} is not connected now, so nothing breaks off.", [shown], "Approve and save"):
                    self.app.root_steps(f"Saving {name}", [(["net-save", x["uuid"] if away else dev], json.dumps(new).encode())], lambda _o: self.again(key))
            p.add_row(row(button("Save", save, "suggested-action"), button("Cancel", lambda: self.pick(key))))
            if known:
                more = [button("New password…", lambda: self.password(known))] if known["ap"] is not None and known["kind"] not in ("", wifi.OPEN, wifi.OWE) else []
                p.add_row(row(*more, button("Forget this network", lambda: self.forget(known), "destructive-action")))
            self.side.show_all()
            changed()
        self.app.bg(look, got)

    def offer(self, choice, text="Use it for this VM"):
        return [button(text, lambda: self.use(choice), "suggested-action")] if self.use else []

    def net(self, p, name):
        """One of libvirt's networks. Returns whether it runs."""
        try:
            n = self.host().open().networkLookupByName(name)
            root, on, auto = ET.fromstring(n.XMLDesc(0)), bool(n.isActive()), bool(n.autostart())
            later = ET.fromstring(n.XMLDesc(core.libvirt.VIR_NETWORK_XML_INACTIVE)) if n.isPersistent() else root
            leases = n.DHCPLeases() if on else []
        except core.libvirt.libvirtError as e:
            p.add_row(label(str(e), "bad"))
            return None
        p.heading(name)
        self.acts(p, lambda: self.edit_net(name), lambda: self.restart_net(name), lambda: self.remove_net(name), button("Edit XML", lambda: self.app.go(f"netxml|{self.uri}|{name}")))
        if on and net_change.facts(root) != net_change.facts(later):
            p.add_row(label("Its settings were changed. They count after a restart of the network.", "caution"))
        fwd, br = root.find("forward"), root.find("bridge")
        kind = fwd.get("mode", "nat") if fwd is not None else "isolated"
        facts = [("State", "active" if on else "stopped"), ("Type", KINDS.get(kind, "Isolated"))]
        if br is not None:
            facts.append(("Device", br.get("name", "")))
        for ip in root.findall("ip"):
            facts.append(("IPv6" if ip.get("family") == "ipv6" else "IPv4", f"{ip.get('address')}/{ip.get('prefix') or ip.get('netmask')}"))
            for r in ip.findall("dhcp/range"):
                facts.append(("Gives out", f"{r.get('start')} to {r.get('end')}"))
        g = p.add_row(Gtk.Grid(row_spacing=6, column_spacing=16))
        for i, (a, b) in enumerate(facts):
            g.attach(label(a, "dim-label"), 0, i, 1, 1)
            g.attach(label(b), 1, i, 1, 1)
        about = {"nat": "VMs reach the internet through this computer, over cable or Wi-Fi. Your home network does not see them.",
                 "isolated": "VMs see only each other and this computer.", "bridge": "VMs join your home network."}
        text = MADE_FOR.get(name) or about.get(kind)
        if text:
            p.add_row(label(text, "dim-label"))
        c = p.add_row(OnOff("Start this network with the computer", auto))
        c.connect("toggled", lambda w: self.app.do("Saving", lambda v=w.get_active(): n.setAutostart(int(v))))
        if self.use and name != gpu.LINK_NET:
            p.add_row(row(*self.offer(f"network={name}")))
        if leases:
            p.add_row(label("VMs on this network", "section"))
            p.add_row(Table(["Name", "Address", "MAC"], [((x.get("hostname") or "", x["ipaddr"], x.get("mac") or ""), None) for x in leases], height=120))
        return on

    def other(self, p, name):
        p.heading(name)
        self.device_acts(p, name, f"dev:{name}")
        p.add_row(label("A bridge that was not made by virtual-virtman. VMs on it join the network that it belongs to."))
        p.add_row(row(*self.offer(f"bridge={name}")))

    def card(self, p, name):
        """A wired card of this computer. One that is plugged into a bridge has no settings of its own: they are the bridge's, so the buttons
        lead there."""
        p.heading(name)
        inside = master(name)
        if inside:
            # a bridge that is not in the list, such as one of libvirt's, is changed from here
            key = next((k for k, *_ in self.items() if k in ("br0" if inside == bridge.NAME else f"dev:{inside}", f"card:{inside}")), self.now)

            def edit():
                if key != self.now:
                    self.pick(key)
                self.edit_dev(inside, key)
            self.acts(p, edit, lambda: self.restart_dev(inside, key), lambda: self.forget_card(inside, key) if key == f"card:{inside}" else self.remove_dev(inside, key))
            p.add_row(label(f"This card is plugged into {inside}. The two share one address, so the buttons here change, restart and remove {inside}.", "dim-label"))
        else:
            self.device_acts(p, name, f"card:{name}")
            p.add_row(label("A wired network card of this computer. It connects the computer itself. VMs reach your home network through a bridge on it. "
                            "The card itself is hardware, so Remove takes away the settings that are saved for it.", "dim-label"))

    def br0(self, p):
        """Is there a bridge? If not, it can be made here, with a way back if the network does not return."""
        p.heading(f"Bridge {bridge.NAME}")
        if bridge.exists():
            self.device_acts(p, bridge.NAME, "br0")
        else:                                   # the same buttons as everywhere, with the reason why they wait
            self.acts(p, *self.explain(f"There is no {bridge.NAME} yet.", f"Press Create {bridge.NAME} below. If that button is missing, the page says what is in the way. Once {bridge.NAME} is there, you can edit, restart and remove it here."))
        p.add_row(label("VMs on it join your home network like any other computer: they get an address from your router, and the other computers can reach them.", "dim-label"))
        slot = p.add_row(Rows())
        slot.add_row(label("Looking at this computer's network…"))

        def found(result):
            if not self.alive or self.now != "br0":
                return
            state, why = result
            for c in slot.get_children():
                c.destroy()
            slot.add_row(label(("✓  " if state == "on" else "!  " if state == "no" else "") + why, *(["good"] if state == "on" else ["caution"] if state == "no" else [])))
            if state == "ready":
                slot.add_row(label("Your network stops for a few seconds while it is made. If it does not come back within 45 seconds, everything is put back as it was.", "dim-label"))
                slot.add_row(row(button(f"Create {bridge.NAME}", lambda: self.app.make_bridge(lambda: self.again("br0")), "suggested-action")))
            elif state == "on":
                slot.add_row(row(*self.offer(f"bridge={bridge.NAME}")))
            else:
                slot.add_row(row(button("Show default instead", lambda: self.pick("net:default"))))
            slot.show_all()
        self.app.bg(bridge.survey, found)

    def leave_new(self):
        """Close the form for a new network and show the first network again. Without this the list has nothing chosen, and the form came back."""
        items = self.items()
        self.now = items[0][0] if items else "new"
        self.fill()

    def new(self, p):
        """The form for a new network, filled in so that it works as it is: a free name and an address that no other network of ours is likely to
        have."""
        p.heading("Create a network")
        f = p.add_row(Form())
        d = self.app.data.get(self.uri)
        used = {n["name"] for n in d["nets"]} if isinstance(d, dict) else set()
        f.entry("name", "Name", next(n for n in ("network", *(f"network{i}" for i in range(2, 99))) if n not in used))
        self.fields(f, dict(mode="nat", device="", ipv4=f"192.168.{100 + len(used)}.1/24", ipv4_dhcp=True, ipv4_first="", ipv4_last="", ipv6="", ipv6_dhcp=False, ipv6_first="", ipv6_last="", domain=""))

        def make():
            a = f.answers()
            if not a["name"].strip() or (a["mode"] in ("bridge", "hostdev") and not a["device"]):
                self.app.message("Fill in the name" + (" and the host device." if a["name"].strip() else "."))
                return
            self.app.do("Creating the network", lambda: self.host().create_network(a), lambda _r: self.again(f"net:{a['name'].strip()}"))
        p.add_row(row(button("Create", make, "suggested-action"), button("Cancel", self.leave_new)))

    # -- the buttons under the list ----------------------------------------

    def _net(self):
        return self.host().open().networkLookupByName(self.now.partition(":")[2])

    def start(self):
        self.app.do("Starting the network", lambda: self._net().create(), lambda _r: self.again(self.now))

    def stop(self):
        name = self.now.partition(":")[2]
        if self.app.ask(f"Stop the network {name}?", "VMs that run on it lose their connection until they are started again.", "Stop"):
            self.app.do("Stopping the network", lambda: self._net().destroy(), lambda _r: self.again(self.now))

    def remove_net(self, name):
        """Remove one of libvirt's networks after a question that names the VMs on it and the programs that need it."""
        def ask(users):
            if not self.alive:
                return
            text = " ".join(x for x in (LINK_LOST.format("without it") if name == gpu.LINK_NET else "", f"It is used by {', '.join(users)}." if users else "No VM uses it.",
                                        f"{'They' if len(users) > 1 else 'It'} won't start without it, until you choose another network." if users else "") if x)
            if self.app.ask(f"Remove the network {name}?", text, "Remove", danger=True):
                def work():
                    n = self.host().open().networkLookupByName(name)
                    lasting = n.isPersistent()
                    if n.isActive():
                        n.destroy()
                    if lasting:                 # one that was only started is gone as soon as it stops
                        n.undefine()
                self.app.do("Removing the network", work, lambda _r: self.again("net:default"))
        self.app.bg(lambda: self.users(network=name), ask)

    def remove_dev(self, dev, key):
        """Remove a bridge of this computer. The question says who uses it, and whether this computer's own connection runs through it."""
        def ask(found):
            users, own, x = found
            who = x["who"]
            if not self.alive:
                return
            ours = key == "br0" and os.path.exists(gpu.P(bridge.STATE))
            by_hand = "" if ours else net_change.no_way_back(dev, x)
            text = " ".join(x for x in (f"It is used by {', '.join(users)}. {'They' if len(users) > 1 else 'It'} won't start without it, until you choose another network." if users else "Nothing that virtual-virtman knows of uses it.",
                                        "This computer's own connection runs through it. The network stops for a few seconds. " +
                                        ("Then the wired connection from before the bridge is back." if ours else
                                         "Then the network card connects by itself, with an address from the router. Servers here may no longer be found at a new address.") if own and not by_hand else "",
                                        f"It belongs to {who}. What runs there loses its network, and {who} may make it again." if who else "") if x)
            if by_hand:                         # never refused: what may happen, how to get out of it, and the person decides
                text = (f"This computer will probably lose its network, because its network card is part of {dev}, and virtual-virtman can't put the old settings back. If you work on this computer from "
                        f"somewhere else, you can't reach it any more.\n\nvirtual-virtman tries to connect the card by itself afterwards. If that fails, run this in a terminal on this computer:\n\n{by_hand}\n\n"
                        "If that does not help, restart the computer. Write this down first.\n\n") + text
            if self.app.ask(f"Remove {dev}?", text, "Remove anyway" if by_hand else "Remove", danger=True):
                # br0 is undone with what was written down when it was made, which brings the earlier settings back
                how = ["bridge", "remove"] if ours else ["net-remove", dev, *(["anyway"] if by_hand else [])]
                self.app.root_steps(f"Removing {dev}", [(how, None)], lambda _o: self.again("br0" if key == "br0" else "net:default"))
        self.app.bg(lambda: (self.users(bridge=dev), bridge.default_route()[0] == dev, net_change.look_up(dev)), ask)

    def forget_card(self, dev, key):
        """Remove for a card: what is saved for it goes, and the card connects by itself again."""
        def ask(drop):
            if self.alive and self.app.ask(f"Remove the settings of {dev}?", f"The card itself is hardware and stays. Its address, gateway and DNS servers go back to automatic. {drop}", "Remove", danger=True):
                self.app.root_steps(f"Removing the settings of {dev}", [(["net-forget", dev], None)], lambda _o: self.again(key))
        self.app.bg(lambda: self.about_drop(dev), ask)

    def users(self, **source):
        """VMs that have a card on this network or bridge, in their saved settings or as they run now, and libvirt's networks that lead to it."""
        def fits(root, path):
            return any(all(e.get(k) == v for k, v in source.items()) for e in root.findall(path))
        out, saved = set(), core.libvirt.VIR_DOMAIN_XML_INACTIVE
        try:
            for d in self.host().open().listAllDomains():
                if any(fits(ET.fromstring(d.XMLDesc(flag)), "devices/interface/source") for flag in ((0, saved) if d.isPersistent() else (0,))):
                    out.add(d.name())
            for n in self.host().open().listAllNetworks() if "bridge" in source else ():
                root = ET.fromstring(n.XMLDesc(0))
                if root.find("forward[@mode='bridge']") is not None and root.find("bridge") is not None and root.find("bridge").get("name") == source["bridge"]:
                    out.add(f"the network {n.name()}")
        except core.libvirt.libvirtError:
            pass
        return sorted(out)

    # -- Wi-Fi -------------------------------------------------------------

    def air(self, p):
        """This computer's own Wi-Fi."""
        p.heading("Wi-Fi of this computer")
        if self.wifi is None:
            self.wifi = wifi.Wifi(lambda: self.alive and self.now == "wifi" and self.fill_air())
        w, self.air_slot, self.air_said, self.air_buttons = self.wifi, Rows(), label(""), Rows()
        if not w.client or not w.cards():       # the same buttons here, too
            self.acts(p, *self.explain("There is no Wi-Fi to change.", "The page says what is missing."))
        if not w.client:
            p.add_row(label("NetworkManager does not run here, or the package gir1.2-nm-1.0 is missing, so Wi-Fi can't be set up here.", "caution"))
            return
        cards = w.cards()
        if not cards:
            p.add_row(label("This computer has no Wi-Fi card, or its driver is missing."))
            return
        top = Gtk.Box(spacing=10)
        switch = OnOff("Wi-Fi", w.on)
        switch.connect("toggled", lambda s: s.get_active() != w.on and w.turn(s.get_active()))
        self.air_switch = switch
        top.pack_start(switch, False, False, 0)
        top.pack_start(self.air_said, True, True, 0)
        p.add_row(self.air_buttons)             # first, as on the page of every other network
        p.add_row(top)
        self.air_card = cards[0]
        if len(cards) > 1:
            f = p.add_row(Form())
            c = f.combo("card", "Card", [(d.get_iface(), d.get_iface()) for d in cards])
            c.connect("changed", lambda _c: (setattr(self, "air_card", next(d for d in cards if d.get_iface() == f["card"])), self.fill_air()))
        p.add_row(self.air_slot)
        p.add_row(row(button("Look again", lambda: w.scan(self.air_card)), button("Hidden network…", self.hidden)))
        p.add_row(label("A bridge can't work over Wi-Fi, because an access point accepts only this computer's own card. VMs reach the internet over Wi-Fi with a NAT network such as "
                        "default. Other computers then can't call the VM.", "dim-label"))
        if self.use and any(k == "net:default" for k, *_ in self.items()):
            p.add_row(row(button("Use default for this VM", lambda: self.use("network=default"))))
        w.scan(self.air_card)
        self.fill_air()

    def fill_air(self):
        """Bring the Wi-Fi part up to date: the switch, the present connection and the networks in reach. Only this part is built again, so that
        the page does not jump while signals come and go."""
        w, said = self.wifi, self.air_said
        said.set_text(w.about(self.air_card))
        self.air_switch.set_active(w.on)
        for c in self.air_slot.get_children():
            c.destroy()
        nets = w.networks(self.air_card) if w.on else []
        for c in self.air_buttons.get_children():
            c.destroy()
        now, dev = next((n for n in nets if n["now"]), None), self.air_card.get_iface()
        # NetworkManager has the password, so connecting again needs nothing from the person
        if now:
            self.acts(self.air_buttons, lambda: self.edit_dev(dev, "wifi", now), lambda: self.app.bg(lambda: self.about_drop(dev), lambda what: self.alive and
                      self.app.ask(f"Restart Wi-Fi on {dev}?", what, "Restart it") and w.join(self.air_card, now, self.told(f"Connecting to {now['name']}"))), lambda: self.forget(now))
        else:
            self.acts(self.air_buttons, *self.explain("No Wi-Fi network is connected.", "Connect to one in the list below. A remembered one can also be changed there with its own Edit… button."))
        self.air_buttons.show_all()
        box = Lines(name="Wi-Fi networks")
        for n in nets:
            line = Gtk.Box(spacing=8)
            words = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            words.pack_start(label(("✓  " if n["now"] else "") + n["name"], *(["good"] if n["now"] else [])), False, False, 0)
            words.pack_start(label(", ".join(x for x in (next(t for least, t in SIGNAL if n["signal"] >= least), wifi.SAID.get(n["kind"], ""), "remembered" if n["known"] else "") if x),
                                   "dim-label"), False, False, 0)
            line.pack_start(words, True, True, 0)
            acts = []
            if n["now"]:
                acts.append(button("Disconnect", lambda: w.leave(self.air_card, self.told("Disconnected"))))
            elif n["ap"] is not None:
                acts.append(button("Connect", lambda n=n: self.join(n)))
            if n["known"]:
                acts.append(button("Edit…", lambda n=n: self.edit_dev(dev, "wifi", n)))
            for b in acts:
                b.set_valign(Gtk.Align.CENTER)
                line.pack_start(b, False, False, 0)
            box.line(line)
        self.air_slot.add_row(box if nets else label("No networks found yet." if w.on else "Turn Wi-Fi on to see the networks.", "dim-label"))
        self.air_slot.show_all()

    def told(self, good):
        """Returns the function that receives the result of a Wi-Fi action. good: what to say when it worked."""
        def done(error):
            if error:
                self.app.message("That did not work.", error)
            else:
                self.app.say(good)
            if self.alive and self.now == "wifi":
                self.fill_air()
        return done

    def join(self, n):
        """Connect to a network. The password is asked for only when it is needed and not known yet. For an open network it says once that others
        can read along."""
        if n["known"] or n["kind"] in (wifi.OPEN, wifi.OWE):
            if n["kind"] == wifi.OPEN and not n["known"] and not self.app.ask(f"Connect to {n['name']}?", "This network is not encrypted. Others nearby can read what is sent without encryption.", "Connect"):
                return
            self.wifi.join(self.air_card, n, self.told(f"Connecting to {n['name']}"))
            return
        self.password(n)

    def password(self, n, hidden=False):
        """The dialog for a name, a password, or both."""
        dlg = ask_card("Hidden network" if hidden else f"Connect to {n['name']}", self.app)
        go = yes_or_cancel(dlg, "Connect")
        area = dlg.get_content_area()
        area.set_spacing(12)
        f = Form()
        area.pack_start(f, True, True, 0)
        if hidden:
            f.entry("name", "Network name", "")
            f.combo("kind", "Protection", [(wifi.PSK, "Password (WPA2)"), (wifi.SAE, "Password (WPA3)"), (wifi.LOGIN, "User name and password"), (wifi.OPEN, "None")])
        f.entry("user", "User name", "")
        f.entry("password", "Password", "", secret=True)
        show = f.check("show", "Show the password")
        entry = f.rows["password"][1]
        entry.set_activates_default(True)
        entry.get_style_context().add_class("private")      # in no report, also while it shows
        show.connect("toggled", lambda c: entry.set_visibility(c.get_active()))
        wrong = label("", "caution")
        area.pack_start(wrong, False, False, 0)

        def check(*_):
            kind = f["kind"] if hidden else n["kind"]
            f.show_rows(kind == wifi.LOGIN, "user")
            f.show_rows(kind != wifi.OPEN, "password", "show")
            bad = "Type the network's name." if hidden and not f["name"] else wifi.problem_with(kind, f["password"], f["user"])
            go.set_sensitive(not bad)
            wrong.set_text(bad)
        for _k, (_l, w, *_h) in f.rows.items():
            if isinstance(w, (Gtk.Entry, Gtk.ComboBox)):
                w.connect("changed", check)
        dlg.show_all()
        check()
        entry.grab_focus() if not hidden else f.rows["name"][1].grab_focus()
        if dlg.run() == Gtk.ResponseType.OK:
            if hidden:
                n = dict(name=f["name"], kind=f["kind"], ap=None, known=self.wifi.known().get(f["name"]), hidden=True)
            self.wifi.join(self.air_card, n, self.told(f"Connecting to {n['name']}"), f["password"], f["user"])
        dlg.destroy()

    def hidden(self):
        self.password(None, hidden=True)

    def forget(self, n):
        """Take a network out of what this computer remembers. Its password goes, too, so it asks first."""
        if self.app.ask(f"Forget {n['name']}?", "Its password and settings are removed from this computer.", "Forget", danger=True):
            self.pick("wifi")
            self.wifi.forget(n, self.told(f"{n['name']} is forgotten"))


def add_to(form, app, uri, options, networks, refresh):
    """The panel below the choice of a network, on the network part of a new VM."""
    def changed():
        networks[:] = app.network_choices(uri)
        refresh()

    def use(choice):
        changed()
        options.choose(choice)
        app.say("Chosen for this VM.")
    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=BETWEEN, margin_top=12)
    box.pack_start(label("Networks on this computer" if uri == gpu.URI else "Networks on that computer", "section"), False, False, 0)
    panel = NetworkPanel(app, uri, "br0" if uri == gpu.URI else "", use, changed)
    box.pack_start(panel, False, False, 0)
    form.attach(box, 0, 40, 2, 1)
    return panel


class NetworkPages:
    """The networks as a page of their own."""
    def page_nets(self, uri, pick=""):
        p = Page("Virtual networks", "Networks for VMs, and those of this computer itself. Pick one in the list to look at it or edit it." if uri == gpu.URI else "Networks that VMs can plug into. Pick one in the list to look at it or edit it.")
        self.network_panel = p.add_row(NetworkPanel(self, uri, pick), expand=True)
        return p

    def page_net(self, uri, name):
        return self.page_nets(uri, f"net:{name}")

    def page_newnet(self, uri):
        return self.page_nets(uri, "new")
