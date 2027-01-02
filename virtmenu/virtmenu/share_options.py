"""The settings that Deskflow's own server has. virtual-virtman takes the place of that server, so this is the only place where they can be chosen.

There are two kinds: those of one screen, in config["own"][id], and those for all screens, in config["options"]. A few are obeyed by the other side
and are only handed on (wire()). The rest is done in share_agent.py. Everything comes from a file, so everything is checked here, once."""
import struct

HERE = "here"                                   # the id of this computer, which has dead corners too
CORNERS = {"tl": "Top left", "tr": "Top right", "bl": "Bottom left", "br": "Bottom right"}
ENDS = {"left": ("tl", "bl"), "right": ("tr", "br"), "top": ("tl", "tr"), "bottom": ("bl", "br")}       # the corners where each edge begins and ends
ROLES = {"shift": "Shift", "ctrl": "Ctrl", "alt": "Alt", "altgr": "Alt Gr", "meta": "Meta", "super": "Super (Windows key)"}
NONE = "none"                                   # a key that does nothing there
LOCKS = {"caps": "Caps Lock", "num": "Num Lock", "scroll": "Scroll Lock"}
LARGEST = 2000                                  # pixels of a dead corner
MOST = 100                                      # MiB of copied text
SCREEN = {"keys": {}, "corners": [], "corner": 0, "half": [], "xtest": False, "focus": False, "aliases": []}
ALL = {"delay": 0, "tap": 0, "lock_off": False, "lock_start": False, "relative": True, "front": False, "most": 1, "beat": 0, "greeting": "Barrier", "hotkeys": []}
GREETINGS = ("Barrier", "Synergy")
# What a hotkey can do. "to" is a screen, a side, or "" for the screen that has the mouse
ACTIONS = {"screen": "Switch to a computer", "side": "Switch in a direction", "next": "Switch to the next computer",
           "toggle": "Lock or unlock the mouse", "lock": "Lock the mouse", "unlock": "Unlock the mouse",
           "tap": "Press and release keys", "press": "Press keys", "release": "Release keys", "restart": "Restart the sharing"}
WITH_KEYS = ("tap", "press", "release")
EVERY = "*"                                     # all screens, for the keys of a hotkey

# The keys as the kernel counts them, left and right. A PC keyboard has no Meta key, and in a VM the key next to Alt is the only one like it
CODES = {"shift": (42, 54), "ctrl": (29, 97), "alt": (56, 100), "altgr": (100, 100), "meta": (125, 126), "super": (125, 126)}
ROLE_OF = {42: ("shift", 0), 54: ("shift", 1), 29: ("ctrl", 0), 97: ("ctrl", 1), 56: ("alt", 0), 100: ("alt", 1), 125: ("super", 0), 126: ("super", 1)}
ALTGR = 0xef7e                                  # what the right Alt key is called where it is Alt Gr, see share_keys.py
# The modifiers of a hotkey: (role, bit in the protocol's mask, key, Deskflow's number of that key)
MODIFIERS = (("ctrl", 2, 29, 0xefe3), ("alt", 4, 56, 0xefe9), ("shift", 1, 42, 0xefe1), ("super", 0x10, 125, 0xefeb))
THOSE = 0x17                                    # the bits of these four. Caps Lock and the like do not count


# ------------------------------------------------ reading them

def whole(value, low, high, other):
    return value if type(value) is int and low <= value <= high else other


def some(value, known):
    """The known ones of a list, in our order."""
    return [k for k in known if k in value] if isinstance(value, list) else []


def checked_screen(data):
    """The settings of one screen, with everything in them that is missing or makes no sense left at Deskflow's default."""
    keys, aliases = data.get("keys"), data.get("aliases")
    return {"keys": {k: v for k, v in keys.items() if k in ROLES and (v in ROLES or v == NONE) and k != v} if isinstance(keys, dict) else {},
            "corners": some(data.get("corners"), CORNERS), "corner": whole(data.get("corner"), 0, LARGEST, 0), "half": some(data.get("half"), LOCKS),
            "xtest": data.get("xtest") is True, "focus": data.get("focus") is True,
            "aliases": [a for a in aliases if isinstance(a, str) and a][:20] if isinstance(aliases, list) else []}


def checked_keys(data):
    """A key with its modifiers, or None. code: the kernel's number. what: Deskflow's. name: for the eye."""
    if not isinstance(data, dict) or not whole(data.get("code"), 1, 767, 0):
        return None
    return {"code": data["code"], "mods": whole(data.get("mods"), 0, THOSE, 0) & THOSE, "what": whole(data.get("what"), 0, 0xffff, 0), "name": str(data.get("name") or data["code"])[:40]}


def checked_all(data):
    """The settings for all screens, in the same way."""
    out = {k: data[k] if isinstance(data.get(k), bool) else v for k, v in ALL.items() if isinstance(v, bool)}
    out.update(delay=whole(data.get("delay"), 0, 60000, 0), tap=whole(data.get("tap"), 0, 60000, 0), most=whole(data.get("most"), 1, MOST, ALL["most"]),
               beat=whole(data.get("beat"), 500, 60000, 0), greeting=data["greeting"] if data.get("greeting") in GREETINGS else ALL["greeting"], hotkeys=[])
    for h in data["hotkeys"] if isinstance(data.get("hotkeys"), list) else ():
        if isinstance(h, dict) and (key := checked_keys(h.get("key"))) and h.get("do") in ACTIONS:
            keys = checked_keys(h.get("keys"))
            if keys or h["do"] not in WITH_KEYS:
                out["hotkeys"].append({"key": key, "up": h.get("up") is True, "do": h["do"], "to": str(h.get("to") or ""), "keys": keys})
    return out


def of(config, uuid):
    """What is chosen for one screen."""
    return {**SCREEN, **config.get("own", {}).get(uuid, {})}


def for_all(config):
    return {**ALL, **config.get("options", {})}


def shown(key):
    """A key with its modifiers, for people."""
    return "+".join([ROLES[role].split(" (")[0] for role, bit, _c, _w in MODIFIERS if key["mods"] & bit] + [key["name"]])


# ------------------------------------------------ what Deskflow and Barrier do themselves

def wire(config, uuid):
    """The options for a computer with Deskflow or Barrier, as the protocol packs them: how many numbers follow, then a name of four letters and a value
    each. Relative movements are not among them: Deskflow would then come in where the mouse was the last time, and not where it crossed."""
    mine, everyone = of(config, uuid), for_all(config)
    pairs = [(code, mine["keys"][role]) for code, role in ((b"MMFS", "shift"), (b"MMFC", "ctrl"), (b"MMFA", "alt"), (b"MMFG", "altgr"), (b"MMFM", "meta"), (b"MMFR", "super")) if role in mine["keys"]]
    pairs = [(code, 0 if to == NONE else NUMBERS[to]) for code, to in pairs]
    pairs += [(code, 1) for code, lock in ((b"HDCL", "caps"), (b"HDNL", "num"), (b"HDSL", "scroll")) if lock in mine["half"]]
    pairs += [(code, 1) for code, on in ((b"XTXU", mine["xtest"]), (b"SFOC", mine["focus"]), (b"_KFW", everyone["front"])) if on]
    if everyone["beat"]:
        pairs.append((b"HART", everyone["beat"]))
    pairs += [(b"CLPS", int(config.get("text", True))), (b"CLSZ", everyone["most"] * 1024)]
    return struct.pack(">I", 2 * len(pairs)) + b"".join(code + struct.pack(">I", value) for code, value in pairs)


NUMBERS = {"shift": 1, "ctrl": 2, "alt": 3, "meta": 4, "super": 5, "altgr": 6}


class Swapped:
    """The swapped modifier keys for a VM with our helper, which knows nothing of that. A key that comes up is what it was when it went down, also when
    the person changes the settings in between. Otherwise it would stay down in the VM."""

    def __init__(self):
        self.down = {}

    def key(self, code, down, what, keys):
        """The key to press instead, or None for none."""
        if not down:
            return self.down.pop(code, code)
        if code not in ROLE_OF:
            return code
        role, right = ROLE_OF[code]
        if what == ALTGR:
            role = "altgr"
        to = keys.get(role, role)
        self.down[code] = code if to == role else None if to == NONE else CODES[to][right]
        return self.down[code]


# ------------------------------------------------ when the pointer may cross

class Gate:
    """Whether a push against an edge is meant to go to the next screen. With a delay, the pointer has to stay at the edge that long. With a double
    tap, it has to leave the edge and come back in time. When both are chosen, either will do, as in Deskflow. All times are in seconds."""
    FAR = 5                                     # pixels from the edge until it counts as gone from there. A hand is never quite still

    def __init__(self):
        self.forget()

    def forget(self):
        self.side = self.since = self.tapped = None
        self.gone = False

    def push(self, side, now, delay, tap):
        """The pointer is pushed against this side. Returns whether it may cross now."""
        if side != self.side:
            self.forget()
            self.side = side
        good = not delay and not tap
        if tap:
            good = self.gone and now - self.tapped <= tap
            self.tapped, self.gone = now, False
        if delay:
            self.since = now if self.since is None else self.since
            good = good or now - self.since >= delay
        if good:
            self.forget()
        return good

    def away(self):
        """The pointer left the edge."""
        self.since, self.gone = None, self.tapped is not None


def corner_at(side, along, size, most):
    """Which corner of a screen the pointer is in, or None. It is pushed against this side, that far along it (0 to 1). size: the screen's.
    most: how many pixels belong to a corner."""
    length = size[1] if side in ("left", "right") else size[0]
    at = along * length
    return ENDS[side][0] if at < most else ENDS[side][1] if at >= length - most else None
