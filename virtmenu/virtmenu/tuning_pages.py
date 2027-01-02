"""The pages with the small settings, under Settings. What there is to set is a table in tuning.py, and every page is made from it in the same way.

Nothing is greyed out and nothing is refused within the limits of a field. Where a value can do harm, a line below it says what may happen, and only once such a value is chosen."""
from gi.repository import Gdk, Gtk

from . import tuning
from .all_off import kill_tip
from .ui import Form, Page, button, label, row


class Field:
    """One setting on a page: its control, its warning, and what the person has chosen."""

    def __init__(self, form, s):
        """form: the ui.Form that gets it. s: a tuning.Setting."""
        self.s, now = s, tuning.shown(s, tuning.found(s))
        usual = tuning.words(s, s.usual)
        hint = " ".join(x for x in (s.hint, f"Usually {usual}." if usual and s.usual != "" else "", "It counts from the next start of virtual-virtman." if s.later else "") if x)
        getattr(self, "_" + s.kind)(form, now, hint)
        self.before = self.get()                # what the control makes of the value. It can be rounded, and that is no change by the person
        self.warning = label("", "caution")
        form.attach(self.warning, 1, form.n, 1, 1)
        form.n += 1
        self.warning.set_no_show_all(True)
        self.look()

    # -- one control for each kind of setting. Each leaves self.get and self.set behind

    def _number(self, form, now, hint):
        s = self.s
        w = Gtk.SpinButton.new_with_range(s.low, s.high, s.step)
        w.set_digits(tuning.digits(s))
        w.set_snap_to_ticks(False)              # any number can be typed. The steps are only for the arrows
        w.set_value(now)
        # The page scrolls with the wheel, and on its way the pointer passes over these fields. The wheel must not change a number that nobody looks at
        w.connect("scroll-event", lambda w, _e: w.stop_emission_by_name("scroll-event"))
        both = Gtk.Box(spacing=8, halign=Gtk.Align.START)
        both.pack_start(w, False, False, 0)
        if s.unit:
            unit = label(s.unit)
            unit.set_line_wrap(False)           # a short word looks broken when a narrow window splits it. The text before the field can wrap instead
            both.pack_start(unit, False, False, 0)
        form._add(s.name, s.text, both, hint)
        form.rows[s.name][0].set_mnemonic_widget(w)
        w.connect("value-changed", self.look)
        self.get, self.set = lambda: round(w.get_value(), 3), w.set_value

    def _choice(self, form, now, hint):
        w = form.combo(self.s.name, self.s.text, self.s.choices, now, hint)
        w.connect("changed", self.look)
        w.connect("scroll-event", lambda w, _e: w.stop_emission_by_name("scroll-event"))
        self.get, self.set = lambda: w.get_active_id() or "", w.set_active_id

    def _check(self, form, now, hint):
        w = form.check(self.s.name, self.s.text, now, hint)
        w.connect("toggled", self.look)
        self.get, self.set = w.get_active, w.set_active

    def _folder(self, form, now, hint):
        box = form.path(self.s.name, self.s.text, now, hint, folder=True)
        self.get, self.set = lambda: box.entry.get_text().strip(), box.entry.set_text

    def _colour(self, form, now, hint):
        w = Gtk.ColorButton(rgba=Gdk.RGBA(*now, 1), title=self.s.text, halign=Gtk.Align.START)
        form._add(self.s.name, self.s.text, w, hint)
        self.get = lambda: tuple(round(x, 4) for x in (w.get_rgba().red, w.get_rgba().green, w.get_rgba().blue))
        self.set = lambda c: w.set_rgba(Gdk.RGBA(*c, 1))

    def look(self, *_):
        """Show the warning that fits the value, or none. While the control is made there is no line for it yet."""
        if hasattr(self, "warning"):
            words = self.s.warn(self.get()) if self.s.warn else ""
            self.warning.set_text(words)
            self.warning.set_visible(bool(words))

    def to_usual(self):
        self.set(tuning.shown(self.s, self.s.usual))


class TuningPages:
    """A part of the window."""

    def page_tune(self, group):
        """One page of small settings. group: its key in tuning.GROUPS."""
        title, why, parts = tuning.GROUPS[group]
        p, fields = Page(title, why), []
        names = Gtk.SizeGroup(mode=Gtk.SizeGroupMode.HORIZONTAL)        # the fields of all parts of the page stand below each other
        for heading, settings in parts:
            p.heading(heading)
            f = p.add_row(Form())
            fields += [Field(f, s) for s in settings]
            for s in settings:
                names.add_widget(f.rows[s.name][0])

        def usual():
            """Only the fields change. Save makes it count, so a wrong click loses nothing."""
            for x in fields:
                x.to_usual()
            self.say("These are the values that virtual-virtman came with. Press Save to use them")
        p.add_row(row(button("Save", lambda: self.save_tuned(fields), "suggested-action"), button("As at first", usual, tip="Puts the values that virtual-virtman came with into the fields above"),
                      *([button("General…", lambda: self.go("prefs"), tip="Firmware, screen, processor and disk format of new VMs")] if group in ("newdisk", "newparts") else []),
                      *([button("Text size…", lambda: self.go("prefs"))] if group == "look" else [])))
        return p

    def save_tuned(self, fields):
        """Keep what the person changed, and let it count at once."""
        tuned, later = dict(self.cfg["tuned"]), False
        for x in fields:
            chosen = x.get()
            if chosen == x.before:
                continue
            s, x.before = x.s, chosen
            value = s.usual if tuning.is_usual(s, chosen) else tuning.meant(s, chosen)
            if value == s.usual:
                tuned.pop(s.name, None)
            else:
                tuned[s.name] = list(value) if s.kind == "colour" else value      # a file of JSON has no tuples, and the two would never be equal, see core.save_config()
            tuning.put(s, value)
            later = later or s.later
        self.cfg["tuned"] = tuned
        self.save()
        self.use_tuned()
        self.say("Saved" + (". Some of it counts from the next start of virtual-virtman" if later else ""))

    def use_tuned(self):
        """What the window has worked out from these values before is worked out again: its colours, its text, its widths and the tip of Kill All."""
        self.theme_now = None                   # fit_colours() does nothing for a theme that it knows already, but colours and cutouts can be other ones now
        self.fit_colours()
        self.screen_now = None                  # so that the monitor is measured again
        w = self.get_window()
        self.use_monitor(self.get_display().get_monitor_at_window(w) if w else None)
        self.fit_side()
        if not self.killing:                    # its countdown has a tip of its own
            self.tools["killall"].set_tooltip_text(kill_tip())
