"""The page "Install Deskflow from here": the installation in a Linux VM whose desktop this window can't show yet. The work is in second_door.py."""
import xml.etree.ElementTree as ET

from gi.repository import GLib, Gtk

from . import core, debug, gpu, guest, programs_report, second_door
from .ui import Form, Page, Scroll, button, label, row


class SecondDoorPages:
    """A part of the window, see App."""
    door_jobs = {}                              # by VM: dict(text, state) of the installation that runs or ran. Replaced, never changed, except for what a job says itself

    def page_fromhere(self, uri, uuid):
        """Two fields and one button. Everything else happens by itself, because whoever is here can't see the VM's desktop."""
        v, job = self.vm(uri, uuid), self.door_jobs.get(uuid)
        p = Page("Install Deskflow from here", "For a Linux VM. You don't need to see its desktop.")
        if not v:
            return p
        running = bool(job and job["state"] == "runs")
        if not running:
            f = p.add_row(Form())
            f.entry("user", "Your name in the VM", self.cfg.get("ssh", {}).get(uuid, {}).get("user", ""), hint="The short sign-in name, in small letters. It is the name of your home folder.")
            secret = f.entry("password", "Your password in the VM", secret=True, hint="Used once, and not saved.")
            secret.set_activates_default(False)
            go = lambda *_: self.from_here(uri, uuid, f["user"].strip(), f["password"])
            secret.connect("activate", go)
            p.add_row(row(button("Install", go, "suggested-action"), button("Back to the screen", lambda: self.go(f"screen|{uri}|{uuid}"))))
        if job:
            p.add_row(label(job["says"], *(["good"] if job["state"] == "done" else ["caution"] if job["state"] == "failed" else [])))
            view = Gtk.TextView(editable=False, monospace=True, margin=6, wrap_mode=Gtk.WrapMode.WORD_CHAR, buffer=job["text"])
            sw = Scroll(vexpand=True, min_content_height=220)
            sw.add(view)
            p.add_row(sw)
            # Follows the last line, as a terminal does
            view.connect("size-allocate", lambda *_: sw.get_vadjustment().set_value(sw.get_vadjustment().get_upper()))
            p.add_row(row(button("Back to the screen", lambda: self.go(f"screen|{uri}|{uuid}")))) if running else None
        # What went wrong is pasted from here into a chat with one press
        p.add_row(row(*self.report_buttons(lambda: (uuid,), lambda app, at: self.door_report(at, uuid))))
        return p

    def door_report(self, uri, uuid):
        """For Copy report: the usual short report, with what this page shows on top of it. The password is in neither: the page's text begins only after it was typed. See report_buttons()."""
        job, rest = self.door_jobs.get(uuid), programs_report.gather(self, uri)
        said = f"{job['state']}: {job['says']}\n{job['text'].get_property('text')}" if job else "not tried since this window was opened"     # read here, on the window's own thread
        return lambda: debug.clean(f"Install Deskflow from here, {said}", debug.names()) + "\n\n" + rest()

    def from_here(self, uri, uuid, user, password):
        """The button Install. A VM that has no text console of this kind yet must be off once. It gets the connection for its card's picture then, too, so that it has to be off only once."""
        v, h = self.vm(uri, uuid), self.hosts[uri]
        if not v:
            return
        if not user or not password or "\n" in user + password:
            self.message("Type your name and your password in the VM first.", "They are those with which you sign in to the VM.", Gtk.MessageType.INFO)
            return
        on, dom = v["state"] != "shut off", h.dom(uuid)
        ready = on and second_door.port(ET.fromstring(dom.XMLDesc(0)))
        if ready:
            self.door_go(uri, uuid, user, password)
            return
        if on and not self.ask(f"Restart {v['name']} once?", "It gets a second way in for this. Save your work in the VM first.", "Shut down and start again"):
            return
        steps = self.picture_steps(uri, uuid, v["name"]) if h.local else []
        if steps is None:
            return

        def define():
            root = h.xml(uuid)
            if second_door.add(root):
                h.define(root)

        def start():
            v = self.vm(uri, uuid)
            if v and self.confirm_hand_over(uri, v, start):
                desk = self.desks.get(f"{uri}|{uuid}")
                if desk:
                    desk.forget()
                self.launch(uri, uuid, lambda: self.door_go(uri, uuid, user, password))

        def defined(_r):
            off = lambda *_: self.when_off(uri, uuid, start, "Shut it down from inside, then press Install again.") if on else start()
            if steps:
                self.root_steps("Preparing the picture", steps, off)
            else:
                off()
        self.do(f"Preparing {v['name']}", define, defined)

    def picture_steps(self, uri, uuid, name):
        """What root does so that the card's picture can come here once the helper is in: [] when nothing is missing or the VM can't have it, None when the person wants to stop."""
        have = (self.gpu_plans().get(uuid) or {}).get("window") or {}
        if have or not self.vm_gpus(uri, uuid):
            return []
        saved = self.hosts[uri].dom(uuid).XMLDesc(2)    # what counts from the next start (VIR_DOMAIN_XML_INACTIVE)
        why, direct = gpu.needs_link(saved), ["direct"]
        if why:
            if gpu.no_link(saved):
                return []
            yes = self.ask_private(name, why)
            if yes is not True:
                return [] if yes == "other" else None
            direct = []
        return [(["picture", uuid, "2560x1440", *direct], None)]      # the size that the page Direct Access begins with. It can be changed there

    def door_go(self, uri, uuid, user, password):
        """The VM runs and has the console: sign in and install, in the background."""
        h, name = self.hosts[uri], self.vm(uri, uuid)["name"]
        job = {"text": Gtk.TextBuffer(), "state": "runs", "says": f"Signing in to {name} and installing. This can take some minutes."}
        self.door_jobs = {**self.door_jobs, uuid: job}
        node = f"fromhere|{uri}|{uuid}"

        def show(line):
            debug.log.info("In %s: %s", name, line)
            GLib.idle_add(lambda: job["text"].insert(job["text"].get_end_iter(), line + "\n") and False)

        def work():
            disc = h.bring_ours(gpu.HELPER_DISC, "helper")
            if disc not in h.cds(uuid).values():
                h.insert_disc(uuid, disc)
            console = second_door.port(ET.fromstring(h.dom(uuid).XMLDesc(0)))
            if not console:
                raise second_door.DoorError("The VM has started without its second way in. Please make a Debug report.")
            wire = second_door.Wire(uri, uuid, console)
            try:
                return second_door.Talk(wire, show, lambda: self.door_jobs.get(uuid) is not job).install(user, password)
            finally:
                wire.close()

        def ended(state, says):
            job.update(state=state, says=says)
            debug.log.info("Deskflow in %s from here: %s. %s", name, state, says)
            if self.current == node:
                self.go(node)

        def done(missing):
            ended("done", "Deskflow is installed." + (f" These parts are missing: {missing}. The VM couldn't get them from the internet." if missing else ""))
            if h.local:
                self.prove_helper(uri, uuid, 60)
                if self.current == node:
                    self.go(f"screen|{uri}|{uuid}")
        self.go(node)
        self.bg(work, done, f"Installing Deskflow in {name}", lambda e: ended("failed", str(e)))

    def from_here_fits(self, uri, uuid):
        """Whether the text about the Deskflow CD offers this: for every VM that isn't Windows."""
        try:
            return guest.likely_system(self.hosts[uri].dom(uuid)) == "linux"
        except core.libvirt.libvirtError:
            return False
