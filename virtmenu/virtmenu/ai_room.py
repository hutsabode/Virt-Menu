"""The page of the AI: the whole left side for questions and answers. The button AI below the list of VMs opens it."""
import time

from gi.repository import GLib, Gtk, Pango

from .here import computer
from .ui import EDGE, Scroll, button, clear, label, row

# What the page offers while nothing was asked yet. A click only writes the words into the line, so that they can be changed before they are sent.
EXAMPLES = {"vm": ("Is this VM set up well?", "Give it more memory", "The monitor stays dark"),
            "draft": ("Give it more memory", "Make the disk larger"),
            "computer": ("Which BIOS settings does passthrough need?", "Create a VM with Windows 11")}


class AiRoom(Gtk.Box):
    """The talk with the AI about the VM that has the cursor in the list, the oldest question on top, and the line to ask at the bottom. Each VM has a
    talk of its own, and so have this computer and a new VM, so a click on another VM changes the page.

    There is one for as long as the program runs, and it is put aside while another page is open. So what is being typed and an answer that is still
    on its way are not lost when the person looks something up on another page."""

    def __init__(self, app):
        """Build the page. The talk scrolls, so that no answer can make the window larger, and the line below it always stays in sight."""
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, margin=16, margin_start=EDGE, margin_end=EDGE)
        self.app, self.shown = app, None
        head = Gtk.Box(spacing=8)
        self.about = label("")
        self.about.set_line_wrap(False)
        self.about.set_ellipsize(Pango.EllipsizeMode.END)       # a long name must not set how narrow the page can get
        self.about.set_yalign(.8)
        head.pack_start(label("AI", "page-title"), False, False, 0)
        head.pack_start(self.about, True, True, 0)
        self.wipe = button("Clear", self.clear_talk, tip="Remove the questions and answers about this one")
        self.wipe.set_no_show_all(True)
        for w in (button("AI model…", lambda: app.go("ai"), tip="Which model answers, and how to get or remove one"), self.wipe):
            w.set_valign(Gtk.Align.CENTER)
            head.pack_end(w, False, False, 0)
        self.pack_start(head, False, False, 0)
        self.lines = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, margin_end=12)
        self.scroll = Scroll(hscrollbar_policy=Gtk.PolicyType.NEVER)
        self.scroll.add(self.lines)
        self.pack_start(self.scroll, True, True, 0)
        self.status, self.spin = label("", "dim-label"), Gtk.Spinner()
        self.status.set_line_wrap(False)
        self.status.set_ellipsize(Pango.EllipsizeMode.END)
        self.entry = Gtk.Entry(width_chars=12)                  # it asks for little and gets all the room that there is
        self.entry.connect("activate", self.ask)
        self.send = button("Ask", self.ask)
        self.line = row(self.entry, self.send, self.spin)
        self.line.set_child_packing(self.entry, True, True, 0, Gtk.PackType.START)
        self.setup = button("Set up the AI", lambda: app.go("ai"), "suggested-action")
        self.setup.set_halign(Gtk.Align.START)
        for w in (self.status, self.line, self.setup):
            self.pack_start(w, False, False, 0)
        self.show_all()

    def open(self):
        """The page comes up: the newest answer is in sight, and the person can type at once."""
        self.shown = None
        self.follow()

    def follow(self):
        """Bring the line in step with what the questions are about now, and with whether there is a model that can answer."""
        subject, ready = self.app.advised or ("computer",), bool(self.app.model())
        v = self.app.vm(*subject[1:]) if subject[0] == "vm" else None
        kind = self.kind = "vm" if v else subject[0] if subject[0] == "draft" else "computer"
        # With its name, because a computer of MeshCentral can have the cursor, and the AI knows nothing about those: "this computer" alone could be that one.
        self.about.set_text("about " + (v["name"] if v else "the new VM" if kind == "draft" else f"{computer()} (this computer)"))
        self.entry.set_placeholder_text(f"Ask about {v['name']}, or say what to do" if v else "Ask, or say what to change in the new VM" if kind == "draft" else
                                        f"Ask about {computer()}, or say which VM you want")
        self.line.set_visible(ready)
        self.setup.set_visible(not ready)
        if self.shown != (subject, ready):                      # not each time, or a text that is being copied would vanish
            self.shown = subject, ready
            self.show_talk()

    kind = "computer"

    def show_talk(self):
        """Show the talk about the VM that has the cursor. The newest is at the bottom, next to the line, as in any other chat."""
        clear(self.lines)
        talk = self.app.talk_about(self.app.advised)
        self.wipe.set_visible(bool(talk))
        for question, answer in talk:
            q, a = label(question), label(answer if answer is not None else "…")
            q.set_markup(f"<b>{GLib.markup_escape_text(question)}</b>")
            a.set_margin_bottom(12)
            for w in (q, a):
                w.set_selectable(True)
                self.lines.pack_start(w, False, False, 0)
        if not talk:
            self.lines.pack_start(label("It answers questions, opens the right page and changes settings. Nothing is saved before you approve it. It runs on this computer "
                                        "only and sends nothing to the internet.", "dim-label"), False, False, 0)
            for text in EXAMPLES[self.kind] if self.app.model() else ():
                b = button(text, lambda t=text: self.write(t))
                b.set_halign(Gtk.Align.START)
                self.lines.pack_start(b, False, False, 0)
        self.lines.show_all()
        self.app.advice.news()                  # the answers are also among the messages
        # The new lines have their height only after the next layout, so going to the end has to wait for it.
        GLib.timeout_add(60, lambda: self.scroll.get_vadjustment().set_value(self.scroll.get_vadjustment().get_upper()) and False)

    def write(self, text):
        """Put words into the line, ready to be changed or sent."""
        self.entry.set_text(text)
        self.entry.grab_focus()
        self.entry.set_position(-1)

    def clear_talk(self):
        """Forget the talk about this VM. A question that the AI still works on stays, because its answer is on its way."""
        subject = tuple(self.app.advised or ("computer",))
        self.app.talks[subject] = tuple(x for x in self.app.talk_about(subject) if x[1] is None)
        self.show_talk()

    def ask(self, *_):
        """Send what is in the line. One question at a time: the model runs on the processor, and two would only make both slower."""
        text = self.entry.get_text().strip()
        if not text or not self.send.get_sensitive():
            return
        self.send.set_sensitive(False)
        self.spin.start()
        self.entry.set_text("")                                 # the question is in the talk now, and the next one can be typed meanwhile
        began = time.monotonic()

        def tick():
            if self.send.get_sensitive():
                return False
            self.status.set_text(f"Thinking… {int(time.monotonic() - began)} s. The first answer takes the longest, often a minute.")
            return True
        tick()
        GLib.timeout_add(1000, tick)
        self.app.ask_here(text, self.ready, lambda e: self.failed(text, e))

    def ready(self):
        """The answer has come, or the page that it leads to is open."""
        self.send.set_sensitive(True)
        self.spin.stop()
        self.status.set_text("")

    def failed(self, text, e):
        """No answer. The question goes back into the line, unless another one is there, so that it need not be typed again."""
        self.ready()
        if not self.entry.get_text():
            self.entry.set_text(text)
        self.app.message("The AI did not answer.", str(e))
