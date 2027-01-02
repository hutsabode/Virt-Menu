"""What the person writes down about computers: whose each one is, what is good to know about it, and what was done there and when.

It is for whoever looks after several computers, of several people, and can't keep all of that in their head. A VM, a computer of MeshCentral and this computer
have the same notes. There is no GTK in here. The pages are in notebook_pages.py.

Everything is in one file of its own and not in the settings, because it is the person's work: a Debug report never has any of it, and the settings can be
thrown away without it. Nothing of it goes into a VM or to a server of MeshCentral."""
import contextlib
import copy
import csv
import datetime
import fcntl
import io
import json
import os
import re
import uuid

from . import core, own_files
from .debug import log

FILE = os.path.join(os.path.dirname(core.CONFIG), "notebook.json")
EMPTY = {"version": 1, "computers": {}, "done": []}
NOBODY = "Without a client"
HERE = "here"                                   # the key of this computer
_seen = {"at": None, "what": EMPTY}             # the file as it was read last, see read()


def key_of(node):
    """What a computer is called in the file, from the id of its row in a list or of one of its pages, or None for what is no computer.

    A VM is known by its UUID alone, so its notes stay when it is moved to another computer and seen through another connection. A computer of MeshCentral is known
    by the id that its server gave it, without the made-up number of the server in our settings, which is another one after signing in anew."""
    kind, *args = node.split("|")
    if kind in (HERE, "herenotes"):
        return HERE
    if kind in ("mesh", "meshnotes", "meshsee", "meshterm", "meshdrives") and len(args) >= 2:
        return f"mesh:{args[1]}"
    return f"vm:{args[1]}" if kind in ("vm", "screen", "notes") and len(args) >= 2 else None


# -- the file ---------------------------------------------------------------

class Unreadable(Exception):
    """The file is there, but it is not what this program writes. Nothing may be saved over it, because it could still be rescued by hand."""


def _load():
    """What the file has now. Raises Unreadable."""
    try:
        with open(FILE, encoding="utf-8") as f:
            found = json.load(f)
    except FileNotFoundError:
        return copy.deepcopy(EMPTY)
    except (OSError, ValueError) as e:
        raise Unreadable(f"The file with your notes can't be read, so nothing is saved over it: {FILE}\n\n{e}") from e
    if not isinstance(found, dict) or not isinstance(found.get("computers"), dict) or not isinstance(found.get("done"), list):
        raise Unreadable(f"The file with your notes has something else in it, so nothing is saved over it: {FILE}")
    return found


def read():
    """All notes, only for reading. The lists ask at every change, so the file is only opened again when it is another one."""
    try:
        s = os.stat(FILE)
        at = (s.st_mtime_ns, s.st_ino, s.st_size)
    except OSError:
        at = None
    if at != _seen["at"] or at is None:
        try:
            _seen.update(at=at, what=_load())
        except Unreadable as e:
            log.warning("%s", e)
            _seen.update(at=at, what=EMPTY)
    return _seen["what"]


@contextlib.contextmanager
def _change():
    """Change the notes: gives what the file has now, and writes it when the block ends well.

    A second virtual-virtman can be open on the monitors of a VM, so the file is locked from reading to writing. The lock is on a file of its own, because the real one is
    exchanged for a new one each time, which also means that a crash never leaves half a file. Only the person's own account can read it."""
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    with open(os.open(FILE + ".lock", os.O_CREAT | os.O_RDWR, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        now = _load()
        yield now
        own_files.write_json(FILE, now, plain=False, mode=0o600, sync=True)         # these words can't be made again, so they have to be on the disk before the old file goes


# -- one computer -----------------------------------------------------------

def about(key):
    """{"client", "text"} of a computer, each "" while nobody has written anything."""
    return {"client": "", "text": "", **read()["computers"].get(key, {})}


def keep(key, name, client, text):
    """Save whose a computer is and what is good to know about it. name: what it is called now, for when it is gone one day."""
    with _change() as now:
        if client.strip() or text.strip():
            now["computers"][key] = {"name": name, "client": client.strip(), "text": text.rstrip()}
        else:
            now["computers"].pop(key, None)


def clients():
    """The names of all clients, each once, in the order of the alphabet. Also those that only something that was done long ago still names."""
    now = read()
    return sorted({c.get("client", "") for c in [*now["computers"].values(), *now["done"]]} - {""}, key=str.casefold)


def rename(old, new):
    """Another name for a client, everywhere. With a name that is there already, the two become one."""
    with _change() as now:
        for c in [*now["computers"].values(), *now["done"]]:
            if c.get("client") == old:
                c["client"] = new.strip()


# -- what was done ----------------------------------------------------------

def write_down(key, name, what, day, minutes=0, which=None):
    """Write down that something was done on a computer, or change what was written there. day: "2026-12-27". which: the id of the one to change.

    The client is written down with it, because a computer can go to somebody else, and what was done before that still belongs to the earlier one. While a computer
    has no client yet, nothing is written, and it counts for the client that the computer gets later, see done()."""
    with _change() as now:
        old = next((d for d in now["done"] if d["id"] == which), None)
        new = dict(what=what.strip(), day=day, minutes=int(minutes))
        if old:
            old.update(new)
        else:
            now["done"].append(dict(id=uuid.uuid4().hex, key=key, name=name, client=now["computers"].get(key, {}).get("client", ""), **new))


def take_out(which):
    """Delete one line of what was done."""
    with _change() as now:
        now["done"] = [d for d in now["done"] if d["id"] != which]


def done(key=None, client=None, since="", until="", words="", names=None):
    """What was done, the newest first. key: only on this computer. client: only for this one, "" for none, and None for all. since, until: the first and the last day.
    words: all of them have to be somewhere in it. names: {key: what a computer is called now}, because it may have another name since then."""
    now, wanted, out = read(), words.casefold().split(), []
    for n, d in enumerate(now["done"]):
        d = {**d, "name": (names or {}).get(d["key"]) or d["name"], "client": d["client"] or now["computers"].get(d["key"], {}).get("client", "")}
        if (key is None or d["key"] == key) and (client is None or d["client"] == client) and (not since or d["day"] >= since) and (not until or d["day"] <= until) \
                and all(w in f"{d['what']} {d['name']} {d['client']} {d['day']}".casefold() for w in wanted):
            out.append((d["day"], n, d))        # of one day, the one that was written last comes first
    return [d for _day, _n, d in sorted(out, key=lambda x: x[:2], reverse=True)]


def day_of(text, today=None):
    """The day that a person typed, as "2026-12-27", or None when it is none. Empty means today. "-1" is yesterday, since work is often written down the day after."""
    today, text = today or datetime.date.today(), text.strip()
    if re.fullmatch(r"-\d{1,4}", text):
        return (today + datetime.timedelta(days=int(text))).isoformat()
    try:
        # No other order of day and month is guessed: 3/4 is two different days, depending on where one lives
        return datetime.date(*map(int, re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text).groups())).isoformat() if text else today.isoformat()
    except (AttributeError, ValueError):
        return None


PERIODS = [("month", "This month"), ("last", "Last month"), ("year", "This year"), ("all", "Any time")]


def period(which, today=None):
    """(first day, last day) of one of the PERIODS, "" for an open end."""
    today = today or datetime.date.today()
    first = today.replace(day=1)
    if which == "last":
        end = first - datetime.timedelta(days=1)
        return end.replace(day=1).isoformat(), end.isoformat()
    # Without an end, so that something with a day in the future is not lost from sight
    return {"month": first.isoformat(), "year": today.replace(month=1, day=1).isoformat()}.get(which, ""), ""


# -- how it reads -----------------------------------------------------------

def time_words(minutes):
    """Hours and minutes, such as "1:30", or "" where nobody counted them."""
    return f"{minutes // 60}:{minutes % 60:02}" if minutes else ""


def as_text(rows):
    """What was done as plain text, for a message to the client: the oldest first, as one tells it."""
    lines = [f"{d['day']}  {d['name']}: {d['what']}" + (f"  ({time_words(d['minutes'])} h)" if d["minutes"] else "") for d in reversed(rows)]
    total = sum(d["minutes"] for d in rows)
    return "\n".join([*lines, *(["", f"Together: {time_words(total)} h"] if total else [])]) + "\n"


def as_table(rows):
    """The same for a spreadsheet, as CSV. The minutes are plain numbers there, so that they can be added up."""
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["Day", "Client", "Computer", "What was done", "Minutes"])
    # A spreadsheet takes a cell that begins with one of these for a formula. The name of a MeshCentral computer comes from that computer, so it isn't to be trusted.
    plain = lambda x: "'" + x if x[:1] in ("=", "+", "-", "@", "\t") else x
    w.writerows([d["day"], plain(d["client"]), plain(d["name"]), plain(d["what"]), d["minutes"] or ""] for d in reversed(rows))
    return out.getvalue()


def lines(key):
    """What the information about a computer says of its notes: [(what, value)], and nothing where nobody has written anything."""
    a, last = about(key), done(key)[:1]
    text = a["text"].strip()
    short = text.split("\n")[0]
    return [*([("Client", a["client"])] if a["client"] else []), *([("Notes", short[:120] + (" …" if text != short[:120] else ""))] if text else []),
            *([("Last done", f"{last[0]['day']}: {last[0]['what'][:120]}")] if last else [])]


def words_of(key):
    """What the search field looks through, besides what a computer says of itself."""
    a = about(key)
    return f"{a['client']} {a['text']}"
