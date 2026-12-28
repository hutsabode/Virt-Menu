"""The window, the notification and the command line."""
import argparse
import logging
import os
import sys
import threading

import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from . import APP_ID, VERSION, ShotError, capture, helper, monitors, report, shortcut, vms


def in_background(work, then):
    """Run work() in a thread, then then(result, error) in the window's thread. Only one of them is set."""
    def run():
        try:
            result, error = work(), None
        except Exception as e:
            if not isinstance(e, ShotError):
                logging.getLogger("allshot").exception("unexpected")
            result, error = None, str(e) or type(e).__name__
        GLib.idle_add(lambda: then(result, error) and False)
    threading.Thread(target=run, daemon=True).start()


def label(text, *classes, **props):
    w = Gtk.Label(label=text, xalign=0, wrap=True, **props)
    for c in classes:
        w.add_css_class(c)
    return w


def open_path(path, window):
    Gtk.FileLauncher.new(Gio.File.new_for_path(path)).launch(window, None, None)


CHECK = 'Get-FileHash "$((Get-Volume -FileSystemLabel ALLSHOT).DriveLetter):\\Windows 11 helper.exe"'


def windows_helper_hash():
    """The SHA-256 of the Windows helper on the drive, written the way PowerShell shows it."""
    with open("/var/lib/allshot/SHA256SUMS", encoding="ascii") as sums:
        for line in sums:
            digest, name = line.split()
            if name == "virtmenu-helper.exe":
                return digest.upper()
    raise ValueError("SHA256SUMS does not list virtmenu-helper.exe")


class SetupDialog(Adw.Dialog):
    """Puts the helper into one VM, step by step, and shows when it works."""

    def __init__(self, window, vm, dom):
        super().__init__(title=f"Set up {vm['name']}", content_width=560, content_height=640)
        self.window, self.vm, self.dom, self.closed, self.works = window, vm, dom, False, False
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, margin_top=12, margin_bottom=24, margin_start=24, margin_end=24)
        box.append(label("This VM draws with its own graphics card, which cannot be seen from outside. A small helper inside "
                         "the VM can take the pictures. All Shot and Virt Menu share it, so you install it once for both."))
        self.state = label("Looking for the helper in the VM…", "heading")
        box.append(self.state)
        self.steps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16, visible=False)
        self.steps.append(self.step("Windows 11", "In the VM, open File Explorer, then the USB drive ALLSHOT. Double-click "
                                    "“Windows 11 helper” and answer Yes.\nWindows may warn about it, because it has no paid "
                                    "signature. Before you allow it, check that the file is the real one. Open PowerShell in the VM "
                                    "and type:", CHECK))
        self.steps.append(label("It must show this. If it shows anything else, do not use the file."))
        self.steps.append(label(windows_helper_hash(), "monospace", selectable=True))
        self.steps.append(self.step("Ubuntu 26.04", "In the VM, click the ALLSHOT drive in the dock to open it. Then open the "
                                    "Terminal and type:", "sudo sh /media/$USER/ALLSHOT/ubuntu-helper.sh"))
        box.append(self.steps)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=box, propagate_natural_height=True, hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)
        self.connect("closed", self.on_closed)
        in_background(lambda: vms.set_up(dom), self.on_ready)

    @staticmethod
    def step(title, text, command=None):
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(label(title, "heading"))
        box.append(label(text))
        if command:
            line = label(command, "monospace", selectable=True)
            line.set_margin_start(12)
            box.append(line)
        return box

    def on_ready(self, result, error):
        if self.closed:
            return
        if error:
            self.state.set_label(error)
            return
        ready, version = result
        self.steps.set_visible(not version)
        if version:
            self.state.set_label("The helper is already in this VM. Taking a picture to check it…")
        elif version == "":
            self.state.set_label("This VM has an older helper that only All Shot could use. Install the new one, which replaces it.")
        elif ready:
            self.state.set_label("Now install it in the VM. Waiting for the helper…")
        else:
            self.state.set_label("Install the helper in the VM as described here. Then shut the VM down and start it again. "
                                 "It gets a private network card for the pictures at that moment.")
        if ready:
            self.listen()

    def listen(self):
        def once():
            version = vms.find_helper(self.dom)
            if not version:
                return None                             # none yet, or still the old one
            try:
                pictures, remarks = helper.shoot(*vms.describe(vms.ET.fromstring(self.dom.XMLDesc(0)))["link"])
                old = helper.numbers(version) < helper.SHIPPED      # it works, but offer ours, and let the user decide
                blind = old and len(pictures) > 1 and not vms.layout(pictures) and helper.numbers(version) < helper.PLACES_SINCE
                if old:
                    vms.plug_stick(self.dom)
                return pictures, remarks, version if old else None, blind
            except helper.NoAnswer:
                return None
        in_background(once, self.on_heard)

    def on_heard(self, answer, error):
        if self.closed:
            return
        if error or not answer:
            if error:
                self.state.set_label(error)
            GLib.timeout_add(1000, lambda: self.closed or self.listen())
            return
        pictures, remarks, old, blind = answer
        self.works = True
        self.steps.set_visible(bool(old))
        ours = ".".join(map(str, helper.SHIPPED))
        if blind:
            self.state.set_label("It works, but this helper does not say how the VM's monitors are arranged, so All Shot puts them side "
                                 "by side. Install the newer one to show them as they are arranged.")
        elif pictures:
            sizes = "; ".join(f"{p['name']}, {p['image'].width} × {p['image'].height}" for p in pictures)
            more = f" The VM has helper {old}. You can install {ours}, the newest one, as described here, or just close this window." if old else ""
            self.state.set_label(f"It works. All Shot can now see this VM's monitors: {sizes}.{more}")
        else:
            self.state.set_label("The helper is installed, but it sees no monitor yet. " + " ".join(remarks))
        if old:                                         # notice when the newer one is there
            GLib.timeout_add(3000, lambda: self.closed or self.listen())

    def on_closed(self, *_):
        self.closed = True
        if self.works:
            in_background(lambda: vms.unplug_stick(self.dom), lambda *_: None)
        self.window.refresh()


class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="All Shot", default_width=720, default_height=780, icon_name=APP_ID)
        self.app, self.settings, self.shown, self.busy, self.conns = app, app.settings, None, False, []
        self.showing, self.rows, self.ticks, self.doms = False, [], {}, {}
        self.toasts = Adw.ToastOverlay()
        header = Adw.HeaderBar()
        folder = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Open the folder with the pictures")
        folder.connect("clicked", self.open_folder)
        header.pack_start(folder)
        debug = Gtk.Button(label="Debug report", tooltip_text="Copy what All Shot did lately, to paste it into a message")
        debug.connect("clicked", self.copy_report)
        header.pack_end(debug)
        self.page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24, margin_top=18, margin_bottom=24, margin_start=12, margin_end=12)
        self.shoot = Gtk.Button(label="Take one picture of everything", halign=Gtk.Align.CENTER)
        self.shoot.add_css_class("suggested-action")
        self.shoot.add_css_class("pill")
        self.shoot.connect("clicked", lambda _b: self.start())
        self.page.append(self.shoot)
        self.problems = label("", "warning", visible=False, selectable=True)
        self.page.append(self.problems)
        self.notes = label("", "dim-label", visible=False, selectable=True)
        self.page.append(self.notes)
        self.latest = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=3, min_children_per_line=2,
                                  row_spacing=12, column_spacing=12, homogeneous=True, visible=False)
        self.page.append(self.latest)
        everything = Adw.PreferencesGroup(title="What to take", description="Combined puts the screens you tick into one picture. "
                                          "Own file saves a screen by itself. Tick either, both or neither for each screen.")
        self.all_row, self.all_ticks = self.row("All screens", "Also counts for VMs that you start later", self.on_all)
        everything.add(self.all_row)
        self.page.append(everything)
        self.screens = Adw.PreferencesGroup(title="Monitors")
        self.machines = Adw.PreferencesGroup(title="Running virtual machines")
        self.page.append(self.screens)
        self.page.append(self.machines)
        self.page.append(self.options())
        clamp = Adw.Clamp(child=self.page, maximum_size=680)
        view = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER))
        view.add_top_bar(header)
        self.toasts.set_child(view)
        self.set_content(self.toasts)
        self.set_default_widget(self.shoot)
        self.set_focus(self.shoot)
        self.refresh()
        self.timer = GLib.timeout_add_seconds(4, self.tick)
        self.connect("close-request", self.on_close)

    def on_close(self, *_):
        GLib.source_remove(self.timer)
        for conn in self.conns:
            conn.close()
        return False

    # -- options

    def options(self):
        group = Adw.PreferencesGroup(title="Options")
        self.keys = Adw.ActionRow(title="Keyboard shortcut", subtitle="Works at any time, also when this window is closed")
        self.keys_label = Gtk.ShortcutLabel(disabled_text="Off", valign=Gtk.Align.CENTER)
        change = Gtk.Button(label="Change", valign=Gtk.Align.CENTER)
        change.connect("clicked", self.change_keys)
        self.keys.add_suffix(self.keys_label)
        self.keys.add_suffix(change)
        group.add(self.keys)
        if shortcut.possible():
            if not self.settings["shortcut_offered"]:
                self.settings["shortcut_offered"] = True
                if not shortcut.taken_by(shortcut.DEFAULT):
                    shortcut.put(shortcut.DEFAULT)
                capture.store(self.settings)
            self.keys_label.set_accelerator(shortcut.get())
        else:
            self.keys.set_subtitle("Add the command “allshot shoot” in your desktop's keyboard settings")
            change.set_visible(False)
        self.delay = Adw.SpinRow.new_with_range(0, 60, 1)
        self.delay.set_title("Wait before taking the pictures")
        self.delay.set_subtitle("Seconds, for example to open a menu first")
        self.delay.set_value(self.settings["delay"])
        self.delay.connect("notify::value", self.on_delay)
        group.add(self.delay)
        self.folder = Adw.ActionRow(title="Save in", subtitle=self.settings["folder"], subtitle_selectable=True)
        pick = Gtk.Button(label="Choose", valign=Gtk.Align.CENTER)
        pick.connect("clicked", self.pick_folder)
        self.folder.add_suffix(pick)
        group.add(self.folder)
        return group

    def on_delay(self, *_):
        self.settings["delay"] = int(self.delay.get_value())
        capture.store(self.settings)

    def pick_folder(self, _b):
        def picked(dialog, result):
            try:
                self.settings["folder"] = dialog.select_folder_finish(result).get_path()
            except GLib.Error:
                return
            self.folder.set_subtitle(self.settings["folder"])
            capture.store(self.settings)
        Gtk.FileDialog(title="Save the pictures in").select_folder(self, None, picked)

    def copy_report(self, _b):
        self.get_clipboard().set(report.text(self.settings, self.shown))
        self.toasts.add_toast(Adw.Toast(title="The report is copied. You can paste it now."))

    def open_folder(self, _b):
        os.makedirs(self.settings["folder"], exist_ok=True)
        open_path(self.settings["folder"], self)

    def change_keys(self, _b):
        dialog = Adw.AlertDialog(heading="Press the new shortcut", body="Backspace turns it off. Escape keeps the current one.")
        dialog.add_response("cancel", "Cancel")
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)

        def pressed(_c, key, _code, state):
            state &= Gtk.accelerator_get_default_mod_mask()
            if key == Gdk.KEY_Escape and not state:
                dialog.close()
            elif key == Gdk.KEY_BackSpace and not state:
                shortcut.put("")
                self.keys_label.set_accelerator("")
                dialog.close()
            elif Gtk.accelerator_valid(key, state) and (state & ~Gdk.ModifierType.SHIFT_MASK or key == Gdk.KEY_Print or
                                                        Gdk.KEY_F1 <= key <= Gdk.KEY_F35):
                name = Gtk.accelerator_name(Gdk.keyval_to_lower(key), state)
                if used := shortcut.taken_by(name):
                    dialog.set_body(f"That one is already used for “{used}”. Press another one.")
                else:
                    shortcut.put(name)
                    self.keys_label.set_accelerator(name)
                    dialog.close()
            return True
        keys.connect("key-pressed", pressed)
        dialog.add_controller(keys)
        # otherwise the desktop would act on shortcuts such as Print itself
        surface = self.get_surface()
        surface.inhibit_system_shortcuts(None)
        dialog.connect("closed", lambda *_: surface.restore_system_shortcuts())
        dialog.present(self)

    # -- the lists

    def tick(self):
        if self.is_visible() and not self.busy:
            self.refresh()
        return True

    def refresh(self):
        def look():
            found, problem = [], None
            try:
                if not self.conns or not all(c.isAlive() for c in self.conns):
                    self.conns = vms.connect()
                found = vms.running(self.conns)
            except ShotError as e:
                problem = str(e)
            return monitors.monitors(), found, problem
        in_background(look, self.on_looked)

    def on_looked(self, result, error):
        screens, found, problem = result or ([], [], error)
        self.doms = {vm["uuid"]: dom for vm, dom in found}
        now = (screens, [vm for vm, _ in found], problem)
        if now == self.shown:
            return
        self.shown = now
        self.show_rows()

    def show_rows(self):
        screens, found, problem = self.shown
        for group, row in self.rows:
            group.remove(row)
        self.rows, self.ticks = [], {}
        for i, m in enumerate(screens):
            self.add(self.screens, f"monitor:{m['id']}", f"Monitor {i + 1}", f"{m['id']}, {m['pixels'][0]} × {m['pixels'][1]}")
        for vm in found:
            text = "Uses its own graphics card" if vm["gpu"] else "Uses 3D acceleration" if vm["accelerated"] else \
                "Has no screen of its own" if not vm["heads"] else "Nothing needed in the VM"
            button = None
            if vm["needs_helper"]:
                button = Gtk.Button(label="Check helper" if vm["link"] else "Set up helper", valign=Gtk.Align.CENTER)
                button.connect("clicked", lambda _b, v=vm: SetupDialog(self, v, self.doms[v["uuid"]]).present(self))
            keys = capture.keys_of(vm["uuid"], capture.names_seen(self.settings, vm["uuid"]))
            for i, key in enumerate(keys):
                title, about = vm["name"], text
                if len(keys) > 1:                       # say which monitor it is, not only its number
                    name, wide, high = self.settings["seen"][vm["uuid"]][i]
                    title, about = f"{title} - Monitor {i + 1}", f"{name}, {wide} × {high}"
                self.add(self.machines, key, title, about, None if i else button)
        self.machines.set_description(problem or (None if found else "None is running now."))
        self.show_ticks()

    def row(self, title, subtitle, changed, extra=None):
        """A line with the two ticks. changed(which, on) is called when the user clicks one."""
        row = Adw.ActionRow(title=title, subtitle=subtitle, use_markup=False)
        if extra:
            row.add_suffix(extra)
        ticks = []
        for i, name in enumerate(("Combined", "Own file")):
            tick = Gtk.CheckButton(label=name, valign=Gtk.Align.CENTER)
            tick.connect("toggled", lambda t, i=i: self.showing or changed(i, t.get_active()))
            row.add_suffix(tick)
            ticks.append(tick)
        return row, ticks

    def add(self, group, key, title, subtitle, extra=None):
        def changed(which, on):
            now = list(capture.choice(self.settings, key))
            now[which] = on
            self.settings["screens"][key] = now
            capture.store(self.settings)
            self.show_ticks()
        row, self.ticks[key] = self.row(title, subtitle, changed, extra)
        group.add(row)
        self.rows.append((group, row))

    def on_all(self, which, on):
        self.settings["default"][which] = on
        for one in self.settings["screens"].values():
            one[which] = on
        capture.store(self.settings)
        self.show_ticks()

    def show_ticks(self):
        self.showing = True
        now = {key: capture.choice(self.settings, key) for key in self.ticks}
        for key, ticks in self.ticks.items():
            for tick, on in zip(ticks, now[key]):
                tick.set_active(on)
        for i, tick in enumerate(self.all_ticks):
            states = {one[i] for one in now.values()} or {self.settings["default"][i]}
            tick.set_inconsistent(len(states) > 1)
            tick.set_active(states == {True})
        self.shoot.set_label("Take one picture of everything" if now and all(one == [True, False] for one in now.values()) else "Take the pictures")
        self.shoot.set_sensitive(not now or any(any(one) for one in now.values()))
        self.showing = False

    # -- taking the pictures

    def start(self):
        """Ask for permission while the window is there, the first time. Then the window steps aside for the pictures."""
        if self.busy:
            return
        self.busy = True
        if any(any(capture.choice(self.settings, f"monitor:{m['id']}")) for m in (self.shown or ([],))[0]):
            in_background(monitors.ask, lambda _r, _e: self.step_aside())       # a No shows up as a problem at the end
        else:
            self.step_aside()

    def step_aside(self):
        self.set_visible(False)
        self.app.take(self.finished, self.settings["delay"] * 1000 + 500)

    def finished(self, result, error):
        self.busy = False
        self.present()
        files, problems, notes = result or ([], [error], [])
        self.show_rows()                        # a VM may have shown that it has more monitors
        self.problems.set_label("\n".join(problems))
        self.problems.set_visible(bool(problems))
        self.notes.set_label("\n".join(notes))
        self.notes.set_visible(bool(notes))
        self.latest.remove_all()
        self.latest.set_visible(bool(files))
        self.latest.set_min_children_per_line(min(len(files), 2) or 1)
        self.latest.set_max_children_per_line(min(len(files), 3) or 1)
        for path in files:
            name = os.path.basename(path)[:-4]
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            picture = Gtk.Picture(file=Gio.File.new_for_path(path), content_fit=Gtk.ContentFit.CONTAIN, height_request=120 if len(files) > 1 else 300,
                                  alternative_text=name)
            box.append(picture)
            box.append(Gtk.Label(label=name, ellipsize=Pango.EllipsizeMode.END))
            button = Gtk.Button(child=box, tooltip_text=f"Open {name}")
            button.connect("clicked", lambda _b, p=path: open_path(p, self))
            self.latest.append(button)
        if files:
            count = f"{len(files)} pictures" if len(files) > 1 else "1 picture"
            toast = Adw.Toast(title=f"{count} saved", button_label="Open folder")
            toast.connect("button-clicked", lambda _t: open_path(os.path.dirname(files[0]), self))
            self.toasts.add_toast(toast)


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)
        self.settings, self.window, self.taking, self.quiet = capture.load(), None, False, False
        for name, kind, run in (("shoot", None, lambda *_: self.shoot_quietly()),
                                ("open", GLib.VariantType("s"), lambda _a, p: open_path(p.get_string(), None))):
            action = Gio.SimpleAction.new(name, kind)
            action.connect("activate", run)
            self.add_action(action)

    def do_activate(self):
        if self.quiet:                          # "allshot shoot": the first activation is GTK's, not the user's
            self.quiet = False
            return
        if not self.window:
            self.window = Window(self)
            self.window.connect("close-request", lambda *_: setattr(self, "window", None))
        self.window.present()

    def take(self, then, after=0):
        if self.taking:
            return
        self.taking = True
        self.hold()

        def done(result, error):
            self.taking = False
            then(result, error)
            self.release()
        GLib.timeout_add(max(after, 1), lambda: in_background(lambda: capture.shoot(self.settings, remember=True), done))

    def shoot_quietly(self):
        """From the keyboard shortcut: no window, only a notification at the end. An open window stays as it is, and in the picture."""
        if monitors.allowed() is None:          # only the first time, and it can only be asked from the window
            self.activate()
            GLib.timeout_add(1500, lambda: self.window and self.window.start())
            return

        def done(result, error):
            files, problems, notes = result or ([], [error], [])
            note = Gio.Notification.new((f"{len(files)} pictures saved" if len(files) > 1 else "1 picture saved") if files
                                        else "No pictures were taken")
            note.set_body("\n".join(problems + notes) or f"Click to open {'it' if len(files) == 1 else 'the folder'}.")
            if files:
                target = files[0] if len(files) == 1 else os.path.dirname(files[0])
                note.set_default_action_and_target("app.open", GLib.Variant("s", target))
            self.send_notification("shot", note)
        self.take(done)


def command_line(argv):
    p = argparse.ArgumentParser(prog="allshot", description="Takes a picture of every monitor and every running virtual machine. "
                                "Without a command it opens the window.")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="command")
    sub.add_parser("shoot", help="take the pictures as set in the window, and show a notification (for a keyboard shortcut)")
    sub.add_parser("list", help="list the monitors and running VMs")
    save = sub.add_parser("save", help="take the pictures and print the file names")
    save.add_argument("--folder", help="save here instead of the usual folder")
    save.add_argument("--monitors", action="store_true", help="only the monitors, or together with --vm")
    save.add_argument("--vm", action="append", metavar="NAME", help="only this VM; can be repeated")
    save.add_argument("--separate", action="store_true", help="a file for each screen instead of one combined picture")
    a = p.parse_args(argv)
    if a.command == "list":
        for m in monitors.monitors():
            print(f"monitor\t{m['id']}\t{m['pixels'][0]}x{m['pixels'][1]}")
        try:
            for vm, _dom in vms.running(vms.connect()):
                print(f"vm\t{vm['name']}\t{'needs helper' if vm['needs_helper'] else 'from outside'}")
        except ShotError as e:
            print(e, file=sys.stderr)
            return 1
        return 0
    if a.command == "save":
        settings = capture.load()
        if a.folder:
            settings["folder"] = os.path.abspath(a.folder)
        if a.vm or a.monitors or a.separate:
            settings.update(screens={}, default=[not a.separate, a.separate])
        try:
            files, problems, notes = capture.shoot(settings, a.monitors or not a.vm, a.vm or ([] if a.monitors else None))
        except ShotError as e:
            files, problems, notes = [], [str(e)], []
        print(*files, sep="\n", end="\n" if files else "")
        for line in problems + notes:                   # a note is no failure, so it does not change the exit code
            print(line, file=sys.stderr)
        return 0 if files and not problems else 1
    return None


def main():
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    logging.getLogger().handlers[0].setLevel(logging.WARNING)       # the terminal gets only trouble, the file everything
    report.start()
    argv = sys.argv[1:]
    service = argv == ["--gapplication-service"]
    code = None if service else command_line(argv)
    if code is not None:
        return code
    app = App()
    if argv == ["shoot"]:
        app.register(None)
        if app.get_is_remote():             # the window is open, or another one is just being taken
            app.activate_action("shoot", None)
            app.get_dbus_connection().flush_sync(None)
            return 0
        app.quiet = True
        GLib.idle_add(app.activate_action, "shoot", None)
        app.hold()
        GLib.timeout_add(3000, lambda: app.release())
    return app.run(["allshot"] + (argv if service else []))
