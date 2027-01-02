"""Where a VM's screen goes. This is the only place in the program that decides it.

Every button that puts a screen on a monitor asks decide(): what was pressed, how things are now, and what the person chose. The answer is a list of steps, the wanted one first. Something can
turn out to be impossible only when it is tried, such as a monitor at the card of a VM whose helper doesn't answer. Then the next step is the nearest thing that can be done. Each step says
why it is there, for the log, so that a Debug report tells which rule sent a screen to a monitor.

The rules came one by one, and each lived beside the button that it was made for. So Full screen and Set Screens could disagree, and nobody could see all cases at once. As a table:

    Pressed       When                                                          What happens
    Full screen   only monitors at VMs' cards were chosen                       the VM shows there, or that ends. With RDP it is refused
                  the VM shows on other monitors by this button                 that ends
    and otherwise, also for Set Screens and a VM without a place:
                  its place is at a card, and nothing else was chosen           there. If that VM doesn't answer, or with RDP, the rows below count
                  one monitor here, no place and no choice                      another VM's card. Without one, it shows at its own card already, so a question
                                                                                offers this monitor. Without either, this monitor
                  several monitors were chosen                                  those. With virtual-virtman's window among them, that window is one of them
                  one was chosen, or is its place                               that one, also where virtual-virtman's window is
                  virtual-virtman's window was dragged beside the main monitor        there
                  anything else                                                 the best monitor beside the main one, see best_monitor()
    Set Screens   another VM is on top of the open VM's place                   the open VM is back there
                  the open VM has no place, and shows                           all of it ends
                  the open VM has no place                                      the arrangement shows, and the VM goes by the order above
                  anything else                                                 the arrangement shows, or ends. A place at a card gets the card's picture or stays
                                                                                as it is, and no other monitor takes its part
    Next VM       it is pressed in the normal window                            all running VMs in turn, in that window
    in full       there is a monitor that no VM has as its place                the VMs without a place in turn, there: where the key was pressed, or where they go round
    screen                                                                      already, or else on the best one
                  every monitor has a VM                                        the VMs without a place in turn, on top where it was pressed, and then that monitor's own
    Arrange       the open VM has a place                                       its monitor is selected
                  its place is unplugged, or there is no main monitor           nothing
                  it is off                                                     the page says so
                  anything else                                                 it goes on the main monitor, as a suggestion. Once shown, that is its place.
                                                                                When another screen is put anywhere before that, it leaves again. One that the person
                                                                                cleared from there isn't suggested again until it is put on a monitor

What is beneath: a VM that the arrangement shows comes back when the one on top leaves. A VM without a place that another one replaced doesn't.

No two rows clash: the first one that fits counts. Two buttons can answer differently for the same VM, and that is meant, because the person likes how each of them works. While virtual-virtman's
window itself is full screen, the button ends that, before anything here is asked, so that the way out depends on nothing.

"Place" is the monitor that the VM has under Arrange. A row that changes here has to change in tests/test_placement.py, which has one test for each. Nothing here needs GTK, a VM or a monitor,
so every case can be tried in a test."""
from collections import namedtuple
from dataclasses import dataclass, field

# What was pressed
FULL, SET, ARRANGE = "Full screen", "Set Screens", "Arrange"
APART = "Full screen beside virtual-virtman"          # Set Screens uses it for the open VM, because that button leaves virtual-virtman's window alone

# What the settings have under "full_on" for a VM
FREE = "free"                                   # it has a place under Arrange, and shall go by the usual order all the same
STAYS = "stays"                                 # its full screen comes where virtual-virtman's window is

# What a step does
END_BESIDE = "end beside"                       # off the other monitors
CARDS = "chosen cards"                          # on all the monitors at VMs' cards that were chosen
END_CARDS = "end chosen cards"
REFUSE = "refuse"                               # it can't be done, and nothing comes close
WAIT = "wait for helpers"                       # it can't be known yet. Ask again in a moment
PLACE_CARD = "its place at a card"              # to: the wall.Piece
OTHER_CARD = "another VM's card"                # to: the wall.Piece
OWN_CARD = "its own card"                       # to: all its wall.Pieces there
BACK = "back on top"                            # to: the monitor where it waits beneath another VM
OFF = "off its place"                           # to: the monitor where the arrangement shows it already
BESIDE = "beside"                               # to: {monitor: its screen, None for the one that shows now}, in windows of their own
MAIN = "main window"                            # virtual-virtman's window becomes the full screen, where it is
END_ALL = "end all"
SHOW_ALL = "show the arrangement"
SHOW_WITH = "show it with the VM"               # the arrangement, and then the VM that is open. For that one decide() is asked again, because what shows has changed
SELECT = "select"                               # to: the key of its monitor
NOTHING = "nothing"
TELL_OFF = "say that it is off"
SUGGEST = "suggest"                             # to: the main monitor's wall.Piece

Step = namedtuple("Step", "does to why", defaults=(None, ""))


@dataclass
class Now:
    """How things are. The defaults are a computer with nothing special, so that a test only names what it is about."""
    monitors: dict = field(default_factory=dict)        # {name: (x, y, width, height)} of this computer
    main: str = None                            # its main monitor. Some desktops name none
    here: str = None                            # the one with virtual-virtman's window
    beside: bool = False                        # this VM shows on other monitors by Full screen or Set Screens, and not as a part of the arrangement
    on_cards: bool = False                      # the same on monitors at VMs' cards
    arranged: bool = False                      # the arrangement shows
    placed_on: tuple = ()                       # monitors where the arrangement shows this VM now
    waits_on: tuple = ()                        # monitors where it would show, but another VM is on top
    used: tuple = ()                            # monitors that have a purpose: something is arranged there, or shows there
    windows: int = 99                           # how many windows of their own the display can have. 0: a terminal. 1: RDP, SPICE and saved remote desktops, whose connection serves one
    sends: bool = True                          # whether its picture can go to a VM's card. During an RDP session the VM itself has only its locked desktop
    local: bool = True                          # it runs on this computer or comes through MeshCentral. A VM on another computer can't send its picture to a card here
    rdp: bool = False
    in_vm: bool = False                         # virtual-virtman itself runs in a VM, where it can't lend monitors
    helpers_new: bool = False                   # it only began to listen for the helpers just now, and VMs with cards are there
    other_cards: tuple = ()                     # wall.Pieces that can be had, see free_monitors()
    own_cards: tuple = ()
    runs: bool = True
    piece: object = None                        # for Arrange: this computer's main monitor on the page
    at: str = None                              # for Arrange: the key of the monitor that has the VM now
    away: bool = False                          # for Arrange: the VM has a place that is not there now


@dataclass
class Wants:
    """What the person chose for this VM."""
    full_on: str = None                         # the settings' entry: None, FREE, STAYS, or a monitor for a saved remote desktop
    way: bool = False                           # full screen as if the VM ran on this computer
    several: dict = field(default_factory=dict)         # {monitor: its screen}, as far as they are there now
    only_cards: bool = False                    # only monitors at VMs' cards were chosen, and one of them can be reached
    cards: bool = False                         # such a monitor can be reached, whatever else was chosen
    place: object = None                        # the wall.Piece of its monitor under Arrange, if it is there now

    @property
    def chosen(self):
        """Whether a choice leads to any monitor now. When it leads nowhere, virtual-virtman looks for one by itself."""
        return self.full_on not in (None, FREE) or self.way or bool(self.several) or self.cards

    @property
    def free(self):
        return self.full_on == FREE


def best_monitor(areas, main, here, chosen=None, taken=()):
    """The monitor for a full screen that takes only one of them. areas: {monitor: (x, y, width, height)}, main: this computer's main one, here: the one with virtual-virtman's window, chosen: what
    the person picked for this VM, which always counts while that monitor is there.

    Otherwise it is not the main monitor, if there is another one, so that this computer's own panel and windows stay in sight beside the VM. A window that is on another one already stays
    there, because the person put it there. Of several, it is one without a purpose, then the largest, and then the leftmost. taken: those that have one, because something is arranged there."""
    if chosen == STAYS:
        return here
    if chosen in areas:
        return chosen
    if here in areas and here != main:
        return here
    others = [m for m in areas if m != main]
    return min(others, key=lambda m: (m in taken, -areas[m][2] * areas[m][3], areas[m][:2])) if others else here


def free_monitors(found, uuid, busy, arranged):
    """Where a full screen goes by itself when this computer has only its main monitor: (monitors at other running VMs' cards, the best first, those at this VM's own card). found: wall.Piece
    list, busy: keys of those that show something else now, arranged: keys of those that got something under Arrange, which come last, since they have a purpose. A monitor without a number
    belongs to a VM that is off or has no helper, so it can't be reached."""
    there = [p for p in found if p.owner and p.number is not None and p.key not in busy]
    others = sorted((p for p in there if p.owner != uuid), key=lambda p: (p.key in arranged, -p.size[0] * p.size[1], p.where is None, p.where or (0, 0), p.key))
    return others, [p for p in there if p.owner == uuid]


def one_monitor(now, wants):
    """The monitor of this computer for a full screen that takes one. A choice in the arrow beside Full screen goes first, then the place under Arrange, whichever monitor it is. A VM without
    a place goes before those that have one, so it takes the best monitor even when something is arranged there."""
    chosen = wants.full_on
    if chosen is None and wants.place:
        chosen = wants.place.mine
    return best_monitor(now.monitors, now.main, now.here, chosen, now.used)


def next_monitor(pressed, monitors, main, owners, going=()):
    """Where the key for the next VM shows it, while VMs fill monitors. pressed: the monitor where the key was pressed. owners: the monitors that a VM has as its place, which stay as they
    are. going: those where a VM without a place shows now. None: the key was pressed at a VM's card, and every monitor here has a VM."""
    free = {m: area for m, area in monitors.items() if m not in owners}
    if pressed in free:
        return pressed
    if there := [m for m in going if m in free]:
        return there[0]
    return (best_monitor(free, main, None) or next(iter(free))) if free else pressed if pressed in monitors else None


def takes_part(places, monitor):
    """Whether a VM is one of the stops there. places: the monitors that it has. One that shows on another monitor is left out, and there is no setting for that, as the person wants it."""
    return not places or monitor in places


def decide(pressed, now, wants):
    """The steps, the wanted one first. Each further one is for when those before it turn out to be impossible. The list is never empty."""
    if pressed == ARRANGE:
        return [_arrange(now)]
    if pressed == SET:
        return [_set_screens(now, wants)]
    if pressed == FULL and (step := _ends_or_cards(now, wants)):
        return [step]
    return _goes_to(pressed, now, wants)


def _ends_or_cards(now, wants):
    """What Full screen does besides showing the VM: the second press ends what the first one began."""
    if wants.only_cards:                        # this computer's monitors stay as they are, because the person wants to go on working there
        if now.on_cards:
            return Step(END_CARDS, why="it shows on the chosen monitors at VMs' cards")
        return Step(REFUSE, why="RDP can't show at VMs' cards") if now.rdp else Step(CARDS, why="only monitors at VMs' cards were chosen")
    return Step(END_BESIDE, why="it shows on another monitor") if now.beside or now.on_cards else None


def _goes_to(pressed, now, wants):
    """Where the VM goes, for Full screen, and for Set Screens when it has no place."""
    steps = []
    if not now.in_vm:
        place = wants.place if not wants.chosen and not wants.free else None
        if place and not place.mine and place.number is not None and now.sends:
            steps.append(Step(PLACE_CARD, place, "its place under Arrange is at a VM's card"))
        if len(now.monitors) == 1 and not wants.chosen and (wants.free or not wants.place) and now.sends and now.local:
            if now.helpers_new:                 # they call within a second. Without waiting for them it would go to the wrong monitor the first time
                return [*steps, Step(WAIT, why="the helpers had no time to call yet")]
            steps += [Step(OTHER_CARD, p, "no choice, and one monitor here: another VM's card comes first") for p in now.other_cards]
            if now.own_cards:
                steps.append(Step(OWN_CARD, now.own_cards, "no choice, and one monitor here: its own card comes next"))
    at = wants.several
    # What was chosen for several monitors goes first. "As if it ran here" may not know its places yet, and is about all monitors, the main one too
    to = now.here if now.here in at or not at and wants.way else next(iter(at)) if at else one_monitor(now, wants)
    places = at or {to: None}
    if (to != now.here or pressed == APART) and len(places) <= now.windows:
        if len(places) == 1 and to in now.waits_on:
            steps.append(Step(BACK, to, "it has its place there, beneath another VM"))
        elif len(places) == 1 and to in now.placed_on:         # the button has to do something that can be seen
            steps.append(Step(OFF, to, "the arrangement shows it there now"))
        else:
            steps.append(Step(BESIDE, places, "the chosen monitors" if at else "its place or its choice" if to == wants.full_on or wants.place and to == wants.place.mine else "the best monitor by the usual order"))
    # Always possible, so it ends the list. to: where it should have gone, if that is another monitor
    steps.append(Step(MAIN, to if to != now.here else None, "it belongs where virtual-virtman's window is" if to == now.here else "this display can't open on another monitor"))
    return steps


def _set_screens(now, wants):
    if now.waits_on and wants.place and wants.place.mine in now.waits_on:
        return Step(BACK, wants.place.mine, "another VM is on top of its place")
    if now.windows and not wants.place:
        return Step(END_ALL, why="the VM without a place shows") if now.beside or now.on_cards else Step(SHOW_WITH, why="the VM has no place")
    return Step(END_ALL, why="the arrangement shows") if now.arranged else Step(SHOW_ALL, why="the arrangement doesn't show")


def _arrange(now):
    if now.at:
        return Step(SELECT, now.at, "it has a monitor")
    if not now.piece or now.away:               # its monitor is away at the moment, and gets it back when it returns
        return Step(NOTHING, why="its place is not there now" if now.away else "this computer has no monitor on the page")
    return Step(SUGGEST, now.piece, "its screen was open") if now.runs else Step(TELL_OFF, why="it is off")
