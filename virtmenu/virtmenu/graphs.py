"""Live performance graphs, one measure per graph."""
import time
import xml.etree.ElementTree as ET

from gi.repository import Gtk

from .core import human
from .ui import label

POINTS = 90


class Graph(Gtk.Box):
    """One curve with its title and the present value in words. The newest value is at the right edge, and the curve moves left."""
    def __init__(self, title):
        """title: what is measured. The scale is not known before the first value, see push()."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.values, self.top = [], None
        head = Gtk.Box()
        head.pack_start(label(title, "section"), False, False, 0)
        self.now = Gtk.Label(label="")
        head.pack_end(self.now, False, False, 0)
        self.pack_start(head, False, False, 0)
        self.area = Gtk.DrawingArea(height_request=90, hexpand=True)
        self.area.connect("draw", self._draw)
        self.pack_start(self.area, True, True, 0)

    def push(self, value, text, top=None):
        """Add a value and forget the oldest one, so that the curve always covers the same span of time.
        text: the value in words. top: the most that is possible, such as 100 percent. None: there is no such limit, and the highest value on
        the curve sets the scale."""
        self.values = (self.values + [value])[-POINTS:]
        self.top = top
        self.now.set_text(text)
        self.area.queue_draw()

    def _draw(self, w, cr):
        """Draw the three guide lines, then the filled area, then the curve on it. The lines take the colour of the theme's text, so that they show
        on light and dark. A curve needs two points, so the first value alone draws nothing."""
        width, height = w.get_allocated_width(), w.get_allocated_height()
        fg = w.get_style_context().get_color(w.get_state_flags())
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.2)
        cr.set_line_width(1)
        for y in (0.5, height / 2, height - 0.5):
            cr.move_to(0, y)
            cr.line_to(width, y)
        cr.stroke()
        if len(self.values) < 2:
            return
        top = self.top or max(self.values) * 1.1 or 1
        step = width / (POINTS - 1)
        x0 = width - step * (len(self.values) - 1)
        pts = [(x0 + i * step, height - 1 - min(v / top, 1) * (height - 2)) for i, v in enumerate(self.values)]
        cr.set_source_rgba(0.13, 0.44, 0.80, 0.15)
        cr.move_to(pts[0][0], height)
        for p in pts:
            cr.line_to(*p)
        cr.line_to(width, height)
        cr.fill()
        cr.set_source_rgb(0.13, 0.44, 0.80)
        cr.set_line_width(2)
        for p in pts:
            cr.line_to(*p)
        cr.stroke()


class Graphs(Gtk.Grid):
    """Several graphs in two columns, or in one, found by their titles."""
    def __init__(self, titles, columns=2):
        """titles: what is measured, in the order of reading."""
        super().__init__(column_spacing=28, row_spacing=6, column_homogeneous=True)
        self.graphs = {}
        for i, t in enumerate(titles):
            self.graphs[t] = Graph(t)
            self.attach(self.graphs[t], i % columns, i // columns, 1, 1)

    def push(self, sample):
        for title, (value, text, top) in (sample or {}).items():
            self.graphs[title].push(value, text, top)


def host_sampler(host):
    """Returns a function that measures the computer: {title: (value, text, top)}.

    libvirt counts processor time from the start of the computer. The load is the difference between two looks, so the numbers of the last look
    are kept here, and the first look has no processor value yet."""
    last = {}

    def sample():
        c = host.open()
        cpu, mem = c.getCPUStats(-1), c.getMemoryStats(-1)
        busy = cpu["user"] + cpu["kernel"]
        total = busy + cpu["idle"] + cpu.get("iowait", 0)
        out = {}
        if last and total > last["total"]:
            pct = 100 * (busy - last["busy"]) / (total - last["total"])
            out["Processor"] = (pct, f"{pct:.0f}%", 100)
        last.update(busy=busy, total=total)
        # Linux keeps files in memory that is free otherwise, and gives it back when it is needed. So that does not count as used.
        used = mem["total"] - mem["free"] - mem.get("buffers", 0) - mem.get("cached", 0)
        out["Memory"] = (used, f"{human(used * 1024)} of {human(mem['total'] * 1024)}", mem["total"])
        return out
    return sample


VM_GRAPHS = ["Processor", "Memory", "Disk", "Network"]


def vm_sampler(host, uuid):
    """Returns a function that measures one VM, like host_sampler().

    Every disk and network card is asked by the name it has on this computer, and added up. One that has no numbers is left out, because the
    others are still worth showing."""
    last = {}

    def sample():
        d = host.dom(uuid)
        if not d.isActive():
            return {t: (0, "off", None) for t in VM_GRAPHS}
        now, info = time.monotonic(), d.info()
        root = ET.fromstring(d.XMLDesc(0))
        disk = net = 0
        for t in root.findall("devices/disk/target"):
            try:
                s = d.blockStats(t.get("dev"))
                disk += max(s[1], 0) + max(s[3], 0)
            except Exception:                   # an empty CD drive has no numbers
                continue
        for t in root.findall("devices/interface/target"):
            try:
                s = d.interfaceStats(t.get("dev"))
                net += max(s[0], 0) + max(s[4], 0)
            except Exception:
                continue
        try:
            m = d.memoryStats()
        except Exception:
            m = {}
        # A VM with the balloon driver tells what it uses inside. Otherwise only what QEMU takes from this computer is known, which can be
        # more than the VM has, because QEMU needs some for itself.
        used = m.get("available", info[2]) - m["unused"] if "unused" in m else m.get("rss", info[2])
        used = min(used, info[1])
        out = {"Memory": (used, f"{human(used * 1024)} of {human(info[1] * 1024)}", info[1])}
        if last:
            dt = now - last["t"] or 1
            pct = min(100, 100 * (info[4] - last["cpu"]) / 1e9 / dt / max(info[3], 1))
            out["Processor"] = (pct, f"{pct:.0f}%", 100)
            for title, key, val in (("Disk", "disk", disk), ("Network", "net", net)):
                rate = max(0, (val - last[key]) / dt)
                out[title] = (rate, f"{human(rate)}/s", None)
        last.update(t=now, cpu=info[4], disk=disk, net=net)
        return out
    return sample
