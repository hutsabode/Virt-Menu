"""The buttons Kill All and Clear Screens below the list of VMs. Both are about all VMs at once, whichever page is open.

Kill All asks every running VM to shut down, and forces off those that still run after five minutes, or after the time that the person has set (see tuning.py). It goes on in the background: the button itself shows the time that is left, because it is in
sight on every page, and a second click on it offers to stop the countdown or to force them off at once.

Clear Screens takes everything off the monitors that virtual-virtman put there, and empties the arrangement. The VMs go on running."""
import time

import libvirt
from gi.repository import GLib

from . import in_vm, spread
from .debug import log

WAIT = 5 * 60                                   # seconds that the VMs have for shutting down
OFF = ("shut off", "crashed", "no state")
FROZEN = ("paused", "suspended")                # libvirt's words for a VM that Suspend froze, and for one that sleeps by itself. Neither can hear the question
CLEARED = "Before Clear Screens"                # what the arrangement is called afterwards under Saved arrangements


def clock(seconds):
    """290.2 as 4:51. Rounded up, so that 0:00 is only there when the time is over."""
    whole = max(0, int(-(-seconds // 1)))
    return f"{whole // 60}:{whole % 60:02d}"


def how_long(seconds):
    """300 as "5 minutes", and 90 as "90 seconds"."""
    whole, unit = (seconds // 60, "minute") if seconds >= 60 and seconds % 60 == 0 else (seconds, "second")
    return f"{whole} {unit}{'' if whole == 1 else 's'}"


def named(names):
    """For a sentence: a, b and c."""
    names = list(names)
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def ask_to_leave(host, uuid):
    """Ask one VM to shut down. Returns (libvirt's number of this run, what went wrong or ""), or None when it is off already. The number is another one each time that a VM starts, so
    force_off() can tell whether it still is the same run. A VM that can't be asked is forced off later like one that doesn't listen."""
    d = host.dom(uuid)
    if not d.isActive():
        return None
    run = d.ID()
    try:
        d.shutdown()
    except libvirt.libvirtError as e:
        return run, str(e)
    return run, ""


def force_off(host, uuid, run):
    """Turn it off, unless it has been off since it was asked. Somebody who started it again wants it to run. Returns whether it was forced."""
    d = host.dom(uuid)
    try:
        if not d.isActive() or d.ID() != run:
            return False
        d.destroy()
    except libvirt.libvirtError as e:
        if e.get_error_code() in (libvirt.VIR_ERR_OPERATION_INVALID, libvirt.VIR_ERR_NO_DOMAIN):     # it went off at this very moment
            return False
        raise
    return True


class Countdown:
    """The VMs of one click on Kill All that may still run."""

    def __init__(self, vms, seconds=None):
        """vms: {(connection, VM): name}. seconds: WAIT, unless it is said"""
        self.names, self.runs, self.until = dict(vms), {}, time.monotonic() + (WAIT if seconds is None else seconds)

    def left(self):
        return self.until - time.monotonic()

    def look(self, state_of):
        """Forget those that are off now, for good: one that starts again was started by somebody. state_of(connection, VM): its state, "" for deleted, None for not known now."""
        for who in list(self.names):
            state = state_of(*who)
            if state is not None and (not state or state in OFF):
                del self.names[who]
        return bool(self.names)


class AllOff:
    """The person's side of it, a part of the window."""
    killing = None                              # the Countdown while one is on

    # -- Kill All

    def state_now(self, uri, uuid):
        """For Countdown.look()."""
        if not isinstance(self.data.get(uri), dict):        # the connection doesn't answer now, which says nothing about the VM
            return None
        v = self.vm(uri, uuid)
        return v["state"] if v else ""

    def kill_all(self):
        """The button. One question first, because forcing off can lose work. While a countdown is on, it leads to the ways to end that."""
        if self.killing:
            self.kill_sooner()
            return
        every = [(uri, v) for uri in self.hosts if isinstance(d := self.data.get(uri), dict) for v in d["vms"]]
        # A frozen VM can't hear the question, so it would always be forced off and lose what it had open, although it was meant to go on later
        vms = {(uri, v["uuid"]): v["name"] for uri, v in every if v["state"] not in (*OFF, *FROZEN)}
        paused = [v["name"] for _uri, v in every if v["state"] in FROZEN]
        dos = {m["uuid"]: m["name"] for m, on in self.dos if on}
        if not vms:
            if dos:                             # nothing to wait for, so no countdown either
                if self.ask(f"Shut down {named(dos.values())}?", "DOS has no shutting down of its own, so DOSBox closes at once. Unsaved work in it is lost.", "Shut down", danger=True):
                    log.info("Kill All: %d DOSBox machines", len(dos))
                    for uuid in dos:
                        self.dos_stop(uuid, ask=False)
                return
            self.say("No VM is running" + (f". Suspended or asleep, and left alone: {named(paused)}" if paused else ""))
            return
        said = self.ask(f"Shut down {'all ' + str(len(vms)) + ' running VMs' if len(vms) > 1 else named(vms.values())}?",
                        (f"{named(vms.values())}\n\n" if len(vms) > 1 else "") +
                        f"Each one is asked to shut down. Whatever still runs after {how_long(WAIT)} is forced off, as if you pulled the plug. Unsaved work in it is then lost, and a system that is "
                        "installing updates can be damaged.\n\nThe button Kill All shows the time that is left. Click it again to stop the countdown."
                        + (f"\n\nVMs that are suspended or asleep can't shut down, so they stay as they are: {named(paused)}." if paused else "")
                        + (f"\n\nDOS can't be asked, so with “Shut down” these DOSBox machines close at once: {named(dos.values())}." if dos else "")
                        + ("\n\nThe window that you are looking at is on a monitor of one of these VMs, and goes away with it." if any(uuid == in_vm.SHOWN_IN for _uri, uuid in vms) else ""),
                        "Shut down all" if len(vms) > 1 else "Shut down", danger=True, other="Ask them, but force nothing")
        if not said or self.killing:
            return
        log.info("Kill All: %d VMs are asked to shut down, %s", len(vms), "and nothing is forced" if said == "other" else f"with {WAIT} seconds until they are forced off")
        count = Countdown(vms)
        for (uri, uuid), name in vms.items():       # each by itself, so that one that hangs doesn't keep the others waiting
            def asked(got, who=(uri, uuid), name=name):
                if got:
                    count.runs[who] = got[0]
                    if got[1]:
                        log.info("Kill All: %s can't be asked: %s", name, got[1])
                self.poll()
            self.bg(lambda host=self.hosts[uri], uuid=uuid: ask_to_leave(host, uuid), asked, failed=lambda e, name=name: log.info("Kill All: %s: %s", name, e))
        self.say(f"Asked to shut down: {named(vms.values())}")
        if said != "other":
            for uuid in dos:
                self.dos_stop(uuid, ask=False)
            self.killing = count
            GLib.timeout_add_seconds(1, self.kill_look, count)
            self.kill_shows()

    def kill_look(self, count):
        """Once a second, on every page."""
        if self.killing is not count or self.closed:
            return False
        try:
            if not count.look(self.state_now):
                self.kill_over("All VMs that were asked are off")
            elif count.left() <= 0:
                self.kill_rest(count)
            else:
                self.kill_shows()
        except Exception:                       # without this, a fault would end the timer without a word, and nothing would ever be forced off
            log.exception("Kill All")
        return self.killing is count

    def kill_shows(self):
        """The time that is left stands on the button, and its tip names the VMs."""
        b, count = self.tools["killall"], self.killing
        b.set_label(f"Kill All {clock(count.left())}" if count else "Kill All")
        b.set_tooltip_text(f"Still running: {named(count.names.values())}. A click stops the countdown, or forces them off now" if count else kill_tip())
        self.show_tab()

    def kill_over(self, text):
        self.killing = None
        log.info("Kill All: %s", text)
        self.kill_shows()
        self.say(text)

    def kill_sooner(self):
        """A second click. The countdown goes on behind the question."""
        count, names = self.killing, named(self.killing.names.values())
        said = self.ask("Force them off now?", f"Still running: {names}. They are forced off in {clock(count.left())}. Forcing them off loses unsaved work in them, and can damage a system that is "
                        "installing updates.\n\nStop the countdown leaves them running until they shut down by themselves.", "Force off now", danger=True, other="Stop the countdown")
        if self.killing is not count:           # it ended while the question was open
            return
        if said == "other":
            self.kill_over("The countdown is stopped. Nothing is forced off")
        elif said:
            self.kill_rest(count)

    def kill_rest(self, count):
        """The time is over: pull the plug of those that still run."""
        self.kill_over(f"Forcing off: {named(count.names.values())}")
        for (uri, uuid), name in count.names.items():
            run = count.runs.get((uri, uuid))
            if run is None:                     # libvirt never answered for it, so nobody knows whether it was asked
                self.say(f"{name} was not forced off, because libvirt didn't answer for it")
                log.info("Kill All: %s is left alone, because libvirt never answered for it", name)
                continue
            self.bg(lambda host=self.hosts[uri], uuid=uuid, run=run: force_off(host, uuid, run),
                    lambda forced, name=name: (log.info("Kill All: %s %s", name, "was forced off" if forced else "was off already, or was started again"), self.poll()),
                    failed=lambda e, name=name: self.message(f"{name} could not be forced off.", str(e)))

    def kill_may_close(self):
        """Closing virtual-virtman ends the countdown, which nobody would think of. Returns whether to close."""
        if not self.killing:
            return True
        return bool(self.ask("Close virtual-virtman during Kill All?", f"Still running: {named(self.killing.names.values())}. They were asked to shut down, but only virtual-virtman can force them off when "
                             f"the {how_long(WAIT)} are over. If you close it now, nothing is forced off.", "Close"))

    # -- Clear Screens

    def clear_screens(self):
        """The button. No question, because no VM stops and the arrangement can be brought back."""
        if self.covers_all():
            self.leave_full("the button Clear Screens")
        for uuid in list(self.spread.elsewhere):            # full screen on monitors at VMs' cards
            self.spread.elsewhere.pop(uuid).end()
        self.wall.end(why="the button Clear Screens")       # the arrangement, and full screens beside virtual-virtman's window
        for _what, loan in list(self.lent.values()):        # what was put on a VM's monitor by hand
            loan.stop()
        kept = self.cfg["wall"]
        now, saved = kept.get("now"), kept.get("saved")
        # Only if there is something: a second click would otherwise replace the arrangement that it keeps with an empty one
        more = {"saved": {**(saved if isinstance(saved, dict) else {}), CLEARED: now}} if now else {}
        self.cfg["full_on"] = {u: m for u, m in self.cfg["full_on"].items() if m in (spread.STAYS, spread.FREE)}       # a monitor by its name is an assignment, too
        self.wall_keep({**kept, "now": {}, "auto": None, "swapped": None, **more})
        log.info("Clear Screens: the arrangement had %s", now or "nothing")
        self.show_tab()
        self.say("All monitors are clear" + (f". The arrangement is empty. Under Arrange, Saved arrangements has the old one as {CLEARED}" if now else ", and nothing is arranged"))


def kill_tip():
    """What the button Kill All does. A function, because the person can change the time, see tuning.py."""
    return f"Asks all running VMs to shut down, and forces off those that still run after {how_long(WAIT)}. It asks you first"


CLEAR_TIP = "Takes every screen off the monitors that it covers, and empties the arrangement. The VMs go on running"
