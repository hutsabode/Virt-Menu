"""Any screen on any monitor: the part that only thinks. The page for it is in wall_pages.py, and the windows that show it are in wall_windows.py.

The desk is what the person sees in front of them: all real monitors, whichever graphics card their cable goes to. There are two kinds.

- This computer's own monitors. Its display settings say where they stand, and the page follows when those change. Dragged here, they change those settings, see own_monitors.py.
- Monitors at a card that a VM has. This computer doesn't see them at all. The helper in the VM tells that they exist and how large they are, but nobody can know where
  they stand on the desk: the VM only knows its own ones. So they wait beside the desk until the person has dragged them to their place once.

A monitor can have cables to both, and is then one monitor. What it says about itself (EDID) tells that: its maker, its model and its serial number. The place is kept
under the same mark, so it is still right when the monitor is plugged in elsewhere or the VM is off."""
import collections
import glob

from . import like_here
from .like_here import overlap

HERE = "here"                                   # the source that leaves a monitor of this computer as it is, with its desktop
VIRTUAL_MAKERS = ("4914", "0000")               # Red Hat's simulated monitor calls itself RHT, which is 0x4914. Zeros are what a dummy without a maker has
NOT_REAL = ("virtual", "virtio", "meta-", "none-")      # beginnings of connectors and cards that have no socket
STEPS = 8                                       # squares of the grid in the width and height of one usual monitor
NEAR = 8                                        # pixels by which two places can differ and still be the same one

# key: under which its place is kept. where: (x, y) on the desk, or None while it waits. size: (width, height) in pixels. mine: its name among this computer's
# monitors, or "". owner: uuid of the VM whose card it is plugged into, or "". number: which of that VM's monitors, from 0, or None when the VM is off. card: the name of the VM's
# graphics card that it is plugged into, or "" when nobody said it.
Piece = collections.namedtuple("Piece", "key name where size mine owner number card", defaults=("",))


def marks_of(data):
    """(maker, model and serial number in hexadecimal, the monitor's own name) out of its EDID, or ("", "") when it is none. The same as place_marks() in helper/show.h does inside
    a VM, so that both can be compared."""
    if len(data) < 128:
        return "", ""
    name = next((data[i + 5:i + 18].split(b"\n")[0].decode("ascii", "replace").strip() for i in range(54, 126, 18) if data[i:i + 4] == b"\0\0\0\xfc"), "")
    return data[8:16].hex(), name


def own_marks(names, base=like_here.DRM):
    """{monitor: marks_of(it)} for this computer's monitors. names: what the desktop calls them."""
    found = {}
    for path in sorted(glob.glob(f"{base}/card*-*/edid")):
        try:
            with open(path, "rb") as f:
                marks = marks_of(f.read())
        except OSError:                         # unplugged at this moment
            continue
        if marks[0]:
            found.setdefault(like_here.plug(path.split("/")[-2].split("-", 1)[1]), marks)
    return {n: found[like_here.plug(n)] for n in names if like_here.plug(n) in found}


def simulated(m):
    """Whether a VM's monitor only exists inside of it, so that no real one stands on the desk. m: lend.Monitor."""
    return m.edid[:4] in VIRTUAL_MAKERS or any(t in split_name(m.name)[1].lower() for t in ("virtio", "red hat", "basic render", "basic display")) or any(t.lower().startswith(NOT_REAL) for t in (m.name, m.model) if t)


def same(a, b):
    """Whether two pairs of marks can come from the same monitor. The maker and the serial number say so. The model number doesn't count then, because some have another one at each socket.

    Cheap monitors all have the same number in place of a serial number. Two of those can be one monitor with two cables, or two monitors of the same kind, and nobody can know which. With
    the same model number they count as one, which the page says, and the person can say that there are two."""
    one, two = a[0], b[0]
    return bool(one and two) and (one == two or one[:4] == two[:4] and one[8:] == two[8:] and not dummy(one[8:]))


def dummy(serial):
    """Whether this only stands in place of a serial number: 0, 1, or the same byte four times, such as 01010101."""
    return len({serial[i:i + 2] for i in range(0, 8, 2)}) == 1 or serial == "01000000"


def key_of(marks, taken, otherwise):
    """What a monitor is remembered by. Two of the same model can both leave out the serial number, and then the second one goes by its socket.
    Two on one card can also have the same name, and then they are counted. With one key for both, the page would show only one of them."""
    if marks[0] and marks[0] not in taken:
        return marks[0]
    return next(k for k in (otherwise, *(f"{otherwise}#{n}" for n in range(2, 1000))) if k not in taken)


def key_at_card(marks, card, uuid, name):
    """What a monitor at a VM's card is remembered by. With a real serial number, the same monitor keeps its place in any socket. Without one, the card has to say which of several of the
    same kind it is: otherwise the one on the NVIDIA card would get the place of the one on the AMD card, as soon as another VM with only the AMD card runs."""
    if marks[0] and not dummy(marks[0][8:]):
        return marks[0]
    return f"{marks[0]}@{brand(card) or card}" if marks[0] and card else marks[0] or f"{uuid}:{name}"


def at_card(monitors, cards):
    """A VM's monitors, each with the graphics card that it is plugged into. Windows names the card, Linux doesn't. This computer knows which cards the VM has, so it fills that in.

    Without it, the monitor of a card that a Windows and a Linux VM take turns with was remembered twice, once with the card in its key and once without. Both stood on the page, and nothing could
    go to the one that still belonged to the VM that is off. monitors: [lend.Monitor]. cards: the names of the VM's cards. With several makers nobody knows which one it is, and it stays as it is."""
    if len({brand(c) or c for c in cards}) != 1:
        return list(monitors)
    return [m if split_name(m.name)[1] or simulated(m) else m._replace(name=f"{m.name}, {cards[0].replace(', ', ' ')}") for m in monitors]


def split_name(name):
    """(what the monitor is called, its graphics card) out of the helper's name for it: "Generic PnP Monitor, NVIDIA GeForce RTX 3050", or only the first of the two."""
    first, _comma, card = name.rpartition(", ")
    return (first, card) if first else (name, "")


def doubles(own, own_marks_, guests, kept):
    """{(uuid, number): key of this computer's monitor} for the monitors at VMs' cards that have a second cable to this computer, so that they stand on the desk already.

    Each monitor of this computer can be only one of them. kept["two"] has the keys of those of which the person said that there are two of the same kind."""
    free, out, two = [], {}, kept.get("two") if isinstance(kept.get("two"), list) else ()
    for name in own:
        if name in own_marks_:
            key = key_of(own_marks_[name], {k for k, _m in free}, f"here:{name}")
            free.append((key, own_marks_[name]))
    free = [(k, m) for k, m in free if k not in two]
    for uuid, monitors in guests.items():
        mine = list(free)                       # for each VM anew, because several can take turns with the card
        for n, m in enumerate(monitors):
            if hit := next((f for f in mine if not simulated(m) and same((m.edid, m.model), f[1])), None):
                mine.remove(hit)
                out[uuid, n] = hit[0]
    return out


def pieces(own, own_marks_, guests, kept):
    """All monitors of the desk, this computer's first.

    own: {name: (x, y, width, height)}. guests: {uuid: [lend.Monitor]} of the VMs that answer now. kept: the settings of the page, as remember() leaves them. A monitor
    of a VM that is off now is still on the desk, so it comes from there."""
    out, places, seen, both = [], _dict(kept, "places"), _dict(kept, "seen"), doubles(own, own_marks_, guests, kept)
    for name, (x, y, w, h) in own.items():
        marks = own_marks_.get(name, ("", ""))
        out.append(Piece(key_of(marks, {p.key for p in out}, f"here:{name}"), marks[1] or name, (x, y), (w, h), name, "", None))
    two = kept.get("two") if isinstance(kept.get("two"), list) else ()
    mine = [own_marks_[p.mine] for p in out if p.mine in own_marks_ and p.key not in two]
    for uuid, monitors in guests.items():
        for n, m in enumerate(monitors):
            if simulated(m) or (uuid, n) in both:
                continue                        # not real, or it has a cable to this computer as well and stands there already
            name, card = split_name(m.name)
            key = key_of((key_at_card((m.edid, m.model), card, uuid, m.name or n), ""), {p.key for p in out}, f"{uuid}:{m.name or n}")
            out.append(Piece(key, m.model or name or f"Monitor {n + 1}", _spot(places.get(key)), (m.width, m.height), "", uuid, n, card))
    for key, was in seen.items():
        if not isinstance(was, dict) or was.get("owner") in guests or any(p.key == key for p in out) or any(same((key.split("@")[0], was.get("name", "")), other) for other in mine):
            continue                            # its VM answers and doesn't have it any more, or it is this computer's now
        if "@" not in key and any(k.startswith(key + "@") for k in (*(p.key for p in out), *seen)):
            continue                            # known under its older name, see matched(). Also when all its VMs are off, or it would be there twice
        size = _spot(was.get("size"))
        if size and min(size) > 0:
            out.append(Piece(key, str(was.get("name") or "Monitor"), _spot(places.get(key)), size, "", str(was.get("owner", "")), None, str(was.get("card") or "")))
    for key, h in _dict(kept, "hand").items():
        if isinstance(h, dict):
            out.append(Piece(key, str(h.get("name") or "Monitor"), _spot(places.get(key)), _spot(h.get("size")) or (1920, 1080), "", str(h.get("owner", "")), None, str(h.get("card") or "")))
    return apart(out)


def offered(found, guests, both, kept):
    """What is on the page and what is not, and why, for the log: one text for each monitor."""
    out = []
    for p in found:
        where = "waits for its place" if p.where is None else f"at {p.where[0]}, {p.where[1]}"
        kind = f"this computer's {p.mine}" if p.mine else "put there by hand" if p.key in _dict(kept, "hand") else f"number {p.number} of VM {p.owner[:8]}" if p.number is not None else f"of VM {p.owner[:8]}, which doesn't answer"
        out.append(f"{p.name} ({kind}, {p.card or 'no card named'}, {p.key}) {where}" if not p.mine else f"{p.name} ({kind}, {p.key}) {where}")
    for uuid, monitors in guests.items():
        for n, m in enumerate(monitors):
            if simulated(m):
                out.append(f"left out: number {n} of VM {uuid[:8]}, {m.name}, because it is not a real monitor")
            elif (uuid, n) in both:
                out.append(f"left out: number {n} of VM {uuid[:8]}, {m.name}, because it is the same monitor as {both[uuid, n]} of this computer")
    return out


# -- monitors that nobody has told yet
#
# A card that is set aside for a VM tells this computer nothing about its monitors. Only the helper does, and only while the VM runs. The person knows them all the same, so they can be put
# on the desk by hand: kept["hand"] is {key: {"name", "card", "addr", "owner", "size"}}. Once the helper tells of the real ones, each takes the place of one that was put there by hand.


def cards_told(kept, cards, found):
    """The settings with one monitor for every card of which none is known yet, or None when nothing is new. It happens once for each card, so one that the person removed stays away.
    cards: {address: (name of the card, uuid of a VM that has it, or "")}."""
    before, hand = kept, _dict(kept, "hand")
    # Several VMs can take turns with a card, and then the monitor belongs to the one that has it now
    moved = {k: {**h, "owner": cards[h["addr"]][1]} for k, h in hand.items() if isinstance(h, dict) and h.get("addr") in cards and h.get("owner") != cards[h["addr"]][1]}
    if moved:
        kept = {**kept, "hand": {**hand, **moved}}
    told = kept.get("cards") if isinstance(kept.get("cards"), list) else []
    # The person sees at least where to begin. A monitor that is on the page already tells by the name of its card that it belongs to this one, or by its VM when that has no other card
    alone = {uuid for _n, uuid in cards.values() if uuid and [u for _n, u in cards.values()].count(uuid) == 1}
    known = lambda name, uuid: any(not p.mine and (brand(p.card) == brand(name) if brand(p.card) else p.owner == uuid and uuid in alone) for p in found)
    new = [a for a, (name, uuid) in cards.items() if a not in told and not known(name, uuid)]
    if not new:
        return kept if kept is not before else None
    kept = {**kept, "cards": [*told, *new]}
    for a in new:
        kept = by_hand(kept, a, *cards[a], auto=True)
    return kept


def by_hand(kept, address, card, uuid, auto=False):
    """The settings with one more monitor at this card. auto: nobody asked for it, see settled()."""
    hand = _dict(kept, "hand")
    n = next(n for n in range(1, 1000) if f"card:{address}:{n}" not in hand)
    return {**kept, "hand": {**hand, f"card:{address}:{n}": {"name": f"{brand(card) or 'Card'} {n}", "card": card, "addr": address, "owner": uuid, "size": [1920, 1080], "auto": auto}}}


def brand(card):
    """Who made the card's chip. Windows and Linux call the same card by different names, but both say this."""
    text = card.lower()
    return next((b for b, words in (("NVIDIA", ("nvidia", "geforce", "quadro")), ("AMD", ("amd", "radeon", "ati ", "advanced micro")), ("Intel", ("intel", "arc "))) if any(w in text for w in words)), "")


def follow(kept, cards, running, answering):
    """The settings with each monitor at the VM that has its card now, or None when nothing is new. Several VMs can take turns with a card. A monitor stayed with the VM whose helper told
    of it last, also when that one was off and another one ran with the card, and then nothing could show on it.
    cards: {address: (name of the card, uuid of the VM that has it, or "")}. running, answering: uuids of VMs that run, and of those whose helper answers. What a helper tells itself is
    better than this guess, so a VM that answers is neither taken from nor given to."""
    seen, moved = _dict(kept, "seen"), {}
    for key, was in seen.items():
        if not isinstance(was, dict) or was.get("owner") in answering:
            continue
        at = [uuid for name, uuid in cards.values() if brand(name) and brand(name) == brand(str(was.get("card") or ""))]
        if len(at) == 1 and at[0] in running and at[0] not in answering and at[0] != was.get("owner"):          # with two cards of one maker nobody knows which one it is
            moved[key] = {**was, "owner": at[0]}
    return {**kept, "seen": {**seen, **moved}} if moved else None


def matched(kept, found, of_vms):
    """The settings after the real monitors took the places of those put there by hand, or None when nothing is to do. of_vms: {uuid: addresses of its cards}. Several at one card
    are taken in their order, which can be wrong. Then the numbers on the monitors show it, and the person swaps them."""
    hand, places, over, now = dict(_dict(kept, "hand")), dict(_dict(kept, "places")), _dict(kept, "over"), _dict(kept, "now")
    swapped = {}                                # {key by hand: key of the real one}
    for p in found:
        if p.number is None or p.where is not None:
            continue                            # not there now, or the person has put it somewhere already
        mine = [k for k, h in hand.items() if k not in swapped and isinstance(h, dict) and h.get("addr") in of_vms.get(p.owner, ()) and (not brand(p.card) or brand(str(h.get("card") or "")) == brand(p.card))]
        mine.sort(key=lambda k: k not in places)                # one with a place is worth more than one that waits as well
        # Before the card was a part of the key, the first one of its kind went by its marks alone, and the second by its VM and the helper's name for it, which ends with the card
        old = next((k for k in places if p.card and k.startswith(f"{p.owner}:") and k.endswith(p.card) and k not in swapped), None) or p.key.split("@")[0]
        if old != p.key and old in places and old not in swapped and not any(q.key == old and q.mine for q in found):
            swapped[old] = p.key
        elif mine:
            swapped[mine[0]] = p.key
    if not swapped:
        return None
    renamed = lambda part: {swapped.get(k, k): v for k, v in part.items()}
    left = kept.get("left")
    return {**kept, "hand": {k: h for k, h in hand.items() if k not in swapped}, "places": renamed(places), "now": renamed(now), "over": {u: renamed(c) if isinstance(c, dict) else c for u, c in over.items()},
            **({"left": [swapped.get(k, k) for k in left]} if isinstance(left, list) else {})}


def settled(kept, found, of_vms):
    """The settings without the monitors that virtual-virtman itself put there for a card of which none was known, once the helper tells of the real ones and each has its place. Otherwise the one
    that stood for them stays on the desk for ever, as a monitor that doesn't exist. None when nothing is to do. One that has a screen stays, so that no choice is lost without a word, and
    so does one that the person added: it may be plugged in later. of_vms: as in matched()."""
    hand, now = _dict(kept, "hand"), _dict(kept, "now")
    gone = set()
    for key, h in hand.items():
        if not isinstance(h, dict) or not h.get("auto", key.endswith(":1")) or key in now:      # before 1.53 it wasn't noted, but the first one at a card nearly always came by itself
            continue
        real = [p for p in found if p.number is not None and h.get("addr") in of_vms.get(p.owner, ()) and brand(p.card) == brand(str(h.get("card") or ""))]
        if real and all(p.where is not None for p in real):
            gone.add(key)
    return {**kept, "hand": {k: h for k, h in hand.items() if k not in gone}, "places": {k: v for k, v in _dict(kept, "places").items() if k not in gone}} if gone else None


def unknown(found, left):
    """The monitors that the person has to put in place first: they wait beside the desk, and nobody has said yet that they may go on waiting. left: the keys of those that may."""
    return [p for p in found if p.where is None and p.key not in (left if isinstance(left, list) else ())]


def _dict(settings, name):
    """A part of the settings. The file can have anything in it, because people edit it."""
    part = settings.get(name)
    return part if isinstance(part, dict) else {}


def _spot(value):
    """A pair of numbers out of the settings, or None."""
    good = isinstance(value, (list, tuple)) and len(value) == 2 and all(isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1 << 20 for v in value)
    return (round(value[0]), round(value[1])) if good else None


def holds(at, x, y):
    """Whether this point is inside the area at: (x, y, width, height)."""
    return at[0] <= x < at[0] + at[2] and at[1] <= y < at[1] + at[3]


def area(piece):
    return (*piece.where, *piece.size)


def apart(found):
    """The display settings of this computer can change so that one of its monitors now stands where a VM's monitor was put. The VM's one then moves to the nearest free
    place. Its remembered place stays as it was, so it goes back there when the display settings do."""
    out = []
    for p in found:
        if p.where is not None and not p.mine:
            others = [area(o) for o in out if o.where is not None]
            if any(overlap(area(p), o) for o in others):
                p = p._replace(where=snap(area(p), others))
        out.append(p)
    return out


def step(others):
    """(across, down): how far the lines of the grid are apart, in pixels of the desk. It goes by the largest monitor, so the grid suits every size."""
    wide, high = max((o[2] for o in others), default=1920), max((o[3] for o in others), default=1080)
    return max(1, wide // STEPS), max(1, high // STEPS)


def snap(at, others):
    """The place that a monitor gets when it is let go at this area: the nearest one that is free and on the grid, or flush with the edge or the corner of another monitor.
    Those are what people mean when they let go about there."""
    x, y, w, h = at
    if not others:
        return round(x), round(y)
    across, down = step(others)
    left, top = min(o[0] for o in others), min(o[1] for o in others)        # the grid begins at the corner of the others, so that its lines meet their edges
    edges = ({v for ox, _y, ow, _h in others for v in (ox - w, ox + ow, ox, ox + ow - w)}, {v for _x, oy, _w, oh in others for v in (oy - h, oy + oh, oy, oy + oh - h)})
    xs, ys = edges[0] | {left + round((x - left) / across) * across}, edges[1] | {top + round((y - top) / down) * down}
    # An edge attracts from half a square further away than a line of the grid, because monitors of different heights mostly stand flush
    far = lambda at, want, flush, gap: abs(at - want) + (0 if at in flush else gap / 2)
    free = [(a, b) for a in xs for b in ys if not any(overlap((a, b, w, h), o) for o in others)]        # never empty: right of all others there is always room
    return min(free, key=lambda p: (far(p[0], x, edges[0], across) ** 2 + far(p[1], y, edges[1], down) ** 2, p))


def like_the_vm(found, uuid, monitors):
    """{key: (x, y)}: this VM's monitors as they stand on its own desktop, for the person who has arranged them there already. As a group they go right of this computer's, or keep the
    place of the first one that was put somewhere. Only an offer: the page does it when its button is pressed."""
    ours = [p for p in found if p.owner == uuid and p.number is not None and p.number < len(monitors)]
    if not ours:
        return {}
    others = [area(p) for p in found if p.where is not None and p not in ours]
    fixed = next((p for p in ours if p.where is not None), None)
    left, top = min(monitors[p.number].x for p in ours), min(monitors[p.number].y for p in ours)
    if fixed:
        dx, dy = fixed.where[0] - monitors[fixed.number].x, fixed.where[1] - monitors[fixed.number].y
    else:
        dx, dy = max((o[0] + o[2] for o in others), default=0) - left, min((o[1] for o in others), default=0) - top
    out = {}
    for p in ours:
        m = monitors[p.number]
        spot = snap((m.x + dx, m.y + dy, *p.size), others) if any(overlap((m.x + dx, m.y + dy, *p.size), o) for o in others) else (m.x + dx, m.y + dy)
        out[p.key] = spot
        others.append((*spot, *p.size))
    return out


def remember(kept, found):
    """The settings with the VMs' monitors that are there now, so that they are still on the page when their VM is off. None when nothing is new."""
    seen = dict(_dict(kept, "seen"))
    answering = {p.owner for p in found if p.number is not None}
    # A monitor that its running VM no longer has was unplugged, or has moved to another card and is known under that one
    seen = {k: v for k, v in seen.items() if isinstance(v, dict) and (v.get("owner") not in answering or any(p.key == k for p in found))}
    for p in found:
        if p.number is not None:
            seen[p.key] = {"name": p.name, "size": list(p.size), "owner": p.owner, "card": p.card}
    return {**kept, "seen": seen} if seen != _dict(kept, "seen") else None


# -- what a monitor shows


def vm_source(uri, uuid, screen=None):
    """The name of a VM's screen in the settings. screen: its number from 0, or None for the main one, whichever that is."""
    return f"vm|{uri}|{uuid}|{'' if screen is None else screen}"


def mesh_source(server, node, screen=None):
    """screen: the agent's number of one monitor, "all" for all in one picture, or None for the first one."""
    return f"mesh|{server}|{node}" + ("" if screen is None else f"|{screen}")


def renumbered(kept, uuid, moves):
    """The settings after this VM has numbered its monitors anew, see screen_numbers.renumbered(). A source can be a value anywhere in them, also in a saved arrangement, so all of them are looked at.
    The names of monitors are keys, and those stay."""
    if isinstance(kept, dict):
        return {k: renumbered(v, uuid, moves) for k, v in kept.items()}
    if isinstance(kept, (list, tuple)):
        return type(kept)(renumbered(v, uuid, moves) for v in kept)
    what = parsed(kept) if isinstance(kept, str) and kept.startswith("vm|") else None
    return vm_source(what[1], uuid, moves.get(what[3], what[3])) if what and what[2] == uuid else kept


def middles(places):
    """Where the middle of each monitor is, as a part of the whole desktop: from 0 to 1 each way. So two lists of the same monitors can be compared, although each
    counts in units of its own. places: [(x, y, width, height)]."""
    left, top = min(p[0] for p in places), min(p[1] for p in places)
    wide, high = max(p[0] + p[2] for p in places) - left, max(p[1] + p[3] for p in places) - top
    return [((x + w / 2 - left) / max(wide, 1), (y + h / 2 - top) / max(high, 1)) for x, y, w, h in places]


def nearest_spot(spots, at):
    """Which of these middles is the nearest to at, as its place in the list."""
    return min(range(len(spots)), key=lambda i: (spots[i][0] - at[0]) ** 2 + (spots[i][1] - at[1]) ** 2)


def paired(theirs, ours):
    """{number of a monitor as an agent has it: key of ours} for this very computer, or {} when it can't be told. theirs: [(number, x, y, width, height)], ours: {key: (x, y, width, height)}.
    The two may count in different units, so the middle of each monitor is compared, as a part of the whole."""
    if not theirs or len(theirs) != len(ours):
        return {}
    keys, spots = list(ours), middles(list(ours.values()))
    out = {n: keys[nearest_spot(spots, at)] for (n, *_), at in zip(theirs, middles([t[1:] for t in theirs]))}
    return out if len(set(out.values())) == len(out) else {}


def parsed(source):
    """("vm", uri, uuid, screen or None), ("mesh", server, node, number of a monitor, "all" or None), ("here",), or None for what makes no sense."""
    kind, *rest = source.split("|") if isinstance(source, str) else ("",)
    if kind == "vm" and len(rest) == 3 and (not rest[2] or rest[2].isdecimal()):
        return kind, rest[0], rest[1], int(rest[2]) if rest[2] else None
    if kind == "mesh" and (len(rest) == 2 or len(rest) == 3 and (rest[2] == "all" or rest[2].isdecimal())):
        return kind, *rest[:2], None if len(rest) == 2 else "all" if rest[2] == "all" else int(rest[2])
    return (HERE,) if source == HERE else None


def shown(kept, found):
    """{key: source} for the monitors that are on the desk now. What was chosen for others stays in the settings, for when they are back."""
    chosen = _dict(kept, "now")
    return {p.key: chosen[p.key] for p in found if parsed(chosen.get(p.key)) not in (None, (HERE,))}


def withdrawn(kept):
    """The settings without the screen that Arrange put on this computer's main monitor by itself, because the person came from it. What it had replaced there is back.

    It is an offer for whoever wants to work with that VM. As soon as the person puts another screen somewhere, they have said what they want, and the offer isn't it. It used to stay and to
    count as chosen from then on. So somebody put a MeshCentral computer on a VM's monitor and pressed Show, and the VM that they had looked at covered this computer's main monitor as well."""
    now, auto, was = dict(_dict(kept, "now")), kept.get("auto"), kept.get("swapped")
    if not (isinstance(auto, list) and len(auto) == 2 and all(isinstance(a, str) for a in auto) and now.get(auto[0]) == auto[1]):
        return kept                             # there is none, or that monitor shows something else by now
    del now[auto[0]]
    ours = isinstance(was, list) and len(was) == 3 and [was[0], was[2]] == auto
    if ours and isinstance(was[1], str) and was[1] not in now.values():        # a screen is on one monitor at a time
        now[auto[0]] = was[1]
    return {**kept, "now": now, "auto": None, **({"swapped": None} if ours else {})}


def declined(kept, key, monitor):
    """The settings after the person cleared this monitor, or all of them with key None. monitor: the key of this computer's main one. A VM that is taken off that one isn't offered there again,
    or it would be back each time that somebody comes to Arrange from its screen, whatever they clear."""
    what = parsed(_dict(kept, "now").get(monitor)) if key in (None, monitor) else None
    if not what or what[0] != "vm":
        return kept
    return {**kept, "declined": [*refused(kept, *what[1:3])["declined"], vm_source(*what[1:3])]}


def refused(kept, uri, uuid):
    """The settings with this VM taken out of those that declined() wrote down. Once the person puts it on a monitor again, Arrange may offer it again as well."""
    was = kept.get("declined")
    return {**kept, "declined": [s for s in (was if isinstance(was, list) else []) if s != vm_source(uri, uuid)]}


def decided(kept, found):
    """shown() without what Arrange only offered, for whatever shows the arrangement while nobody is looking at the page and presses Show there."""
    return {k: s for k, s in shown(kept, found).items() if kept.get("auto") != [k, s]}


def placed_at(now, uri, uuid):
    """The key of the monitor that shows a screen of this VM, whichever screen it is, or None."""
    return next((k for k, s in now.items() if (what := parsed(s)) and what[:3] == ("vm", uri, uuid)), None)


def of_vm(kept, found, uuid):
    """Where the full screen of one VM goes by what was arranged for it: ({monitor of this computer: screen}, {key of a monitor at a VM's card: screen}). Screens count from 0, and None is the
    main one, whichever that is. Monitors at cards are in it also while they are not there, because their VM can start later.

    One monitor with the VM's main screen gives nothing here. It is only the place for the VM, and full screen then shows there whatever the person looks at, see placement.one_monitor()."""
    names, there, auto = {p.key: p.mine for p in found if p.mine}, {p.key for p in found}, kept.get("auto")
    mine = {k: what[3] for k, s in _dict(kept, "now").items() if (what := parsed(s)) and what[0] == "vm" and what[2] == uuid and auto != [k, s] and (k in there or "@" in k)}
    if len(mine) == 1 and None in mine.values():
        return {}, {}
    return {names[k]: s for k, s in mine.items() if k in names}, {k: s for k, s in mine.items() if k not in names}


def adopted(kept, uri, uuid, name, own, first, found):
    """The settings after a choice from the former page "Full screen of ..." became a part of the arrangement, as (kept, what is left of own). That page kept its choices apart: own is
    {monitor of this computer: screen}, and kept["over"] has the same for monitors at VMs' cards. So the two pages could say different things about one VM.

    Nothing that is arranged already is replaced. Where both have something else for this VM or for a monitor, the old choice goes to the saved arrangements, under a name that says what it
    is. first: the number of the VM's main screen. A monitor of this computer that is unplugged now is known only by its name, so its part waits until it is there."""
    good = lambda s: isinstance(s, int) and not isinstance(s, bool) and s >= 0
    names, over = {p.mine: p.key for p in found if p.mine}, _dict(kept, "over")
    mine = over.get(uuid) if isinstance(over.get(uuid), dict) else {}
    old = {**{names[m]: s for m, s in own.items() if m in names}, **mine}
    old = {k: vm_source(uri, uuid, None if s == first else s) for k, s in old.items() if good(s)}
    now, rest = _dict(kept, "now"), {m: s for m, s in own.items() if m not in names and good(s)}
    kept = {**kept, "over": {u: c for u, c in over.items() if u != uuid}}
    if not old or all(now.get(k) == s for k, s in old.items()):
        return kept, rest
    if any(k in now for k in old) or any((what := parsed(s)) and what[:3] == ("vm", uri, uuid) for s in now.values()):
        return {**kept, "saved": {**_dict(kept, "saved"), f"{name}, its full screen before": old}}, rest
    return {**kept, "now": {**now, **old}}, rest


def itself(found, uuid, monitors, stands):
    """{key: screen}: which of its screens a VM shows by itself on each monitor at its own card. The part of the helper that knows the monitors counts them from
    left to right, and the part that sends the picture goes by the graphics card. So both are matched by where they stand, which only says it when all of them
    have the same offset. monitors: the VM's lend.Monitor list, stands: {screen: area} as Direct Access has it."""
    if not monitors or not stands:
        return {}
    corner = lambda areas: (min(a[0] for a in areas), min(a[1] for a in areas))
    (mx, my), (sx, sy) = corner([tuple(m[:2]) for m in monitors]), corner(list(stands.values()))
    out = {}
    for p in found:
        if p.owner == uuid and p.number is not None and p.number < len(monitors):
            x, y = monitors[p.number].x - mx + sx, monitors[p.number].y - my + sy
            # Direct Access knows the places only as parts of the whole desktop, so they come back a few pixels off
            near = [s for s, a in stands.items() if abs(a[0] - x) <= NEAR and abs(a[1] - y) <= NEAR]
            if len(near) == 1:
                out[p.key] = near[0]
    return out


def spread_out(found, sources):
    """One button for a whole VM: {key: source}, its screens on this computer's monitors, from left to right and from top to bottom. Monitors that get none stay as they are."""
    own = sorted((p for p in found if p.mine), key=lambda p: (p.where, p.key))
    return dict(zip((p.key for p in own), sources))


def plan(found, chosen):
    """How to show it: (windows, loans).

    windows: [(monitor of this computer, source)]. loans: [(VM that owns the monitor, its number there, source)] for monitors that this computer can only reach through that
    VM, see lend.py. That can be one of the VM's own screens, on a monitor that would show another one of them. Whether it is that very screen, which is there by itself, only
    the helper's picture tells, so lend.OwnScreen looks."""
    windows, loans = [], []
    for p in found:
        source = chosen.get(p.key)
        what = parsed(source)
        if what in (None, (HERE,)):
            continue
        if p.mine:
            windows.append((p.mine, source))
        else:
            loans.append((p.owner, p.number, source))
    return windows, loans


def bounds(found, spare=1):
    """(x, y, width, height) of the desk that the page draws: all monitors in place, and room for one more monitor on each side to drag to. spare: how many."""
    areas = [area(p) for p in found if p.where is not None] or [(0, 0, 1920, 1080)]
    wide, high = max(p.size[0] for p in found) if found else 1920, max(p.size[1] for p in found) if found else 1080
    left, top = min(a[0] for a in areas) - wide * spare, min(a[1] for a in areas) - high * spare
    return left, top, max(a[0] + a[2] for a in areas) + wide * spare - left, max(a[1] + a[3] for a in areas) + high * spare - top
