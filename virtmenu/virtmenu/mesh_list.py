"""What a list of MeshCentral computers shows: first the servers, inside a server its groups, and inside a group its computers. A double click goes in.

With hundreds of computers in one list, nobody finds anything, and each step here is short enough to look through. The list on the right side and the page
for arranging screens both use this, so that they always show the same. There is no GTK in it: each of them draws the rows in its own way.

A place says how far in one is: () for the servers, (server,) for its groups, (server, group) for the computers of that group. The server is the
made-up number that the settings have for it."""
import time
from collections import namedtuple

# kind: "server", "group", "computer", "up" for the way back, or "note" for something that leads nowhere further in.
# place: where a double click leads. None for a computer and a note. sid: the server that it belongs to, "" for the way back to the servers.
# name: what the row is called. on, of: how many computers in it are on, and how many there are. computer: the mesh.Computer. note: what is wrong with the server.
Row = namedtuple("Row", "kind place sid name on of computer note", defaults=(None, "", "", 0, 0, None, ""))
NO_GROUP = "No group"


def state_of(server):
    """What is wrong with the connection to a server, in two words, or "". It is said in the list itself, because computers are missing or old then."""
    return "" if server and server.connected else "not connected" if not server or server.problem else "connecting"


def named(c, every):
    """What a computer is called in a list. When another one of the same server has the same name, one that is off also says when it was there last. That is mostly an old entry: MeshCentral makes a new one when a
    computer is installed anew and keeps the old one, which then never comes back. every: the computers of that server."""
    last = getattr(c, "last", 0)
    twin = not c.on and last and any(x is not c and x.name.casefold() == c.name.casefold() for x in every)
    return f"{c.name}, last on {time.strftime('%Y-%m-%d', time.localtime(last))}" if twin else c.name


def look(settings, servers, place=()):
    """What stands at a place: (the place, what it is called, [Row]). settings: the servers in the settings, with "id" and "name". servers: {id: mesh.Server}.

    The place that comes back can be a shorter one: a server can be taken out and a group can lose its last computer while one looks at them."""
    known = {s["id"]: s["name"] for s in settings}
    if not place or place[0] not in known:
        rows = []
        for sid, name in known.items():
            server = servers.get(sid)
            every = server.computers if server else ()
            rows.append(Row("server", (sid,), sid, name, sum(c.on for c in every), len(every), None, state_of(server)))
        return (), "", rows
    sid, name = place[0], known[place[0]]
    server = servers.get(sid)
    every = server.computers if server else ()
    inside = [c for c in every if len(place) > 1 and c.group == place[1]]
    if inside:
        return (sid, place[1]), place[1] or NO_GROUP, [Row("up", (sid,), sid, name), *(Row("computer", None, sid, named(c, every), int(c.on), 1, c) for c in inside)]
    groups = {}
    for c in every:                             # in the order that the server's list has
        groups.setdefault(c.group, []).append(c)
    rows = [Row("up", (), "", "all servers"), *(Row("group", (sid, g), sid, g or NO_GROUP, sum(c.on for c in cs), len(cs)) for g, cs in groups.items())]
    if wrong := state_of(server):
        rows.append(Row("note", None, sid, wrong.capitalize(), note=wrong))
    elif not every:
        rows.append(Row("note", None, sid, "No computers yet", note="empty"))
    return (sid,), name, rows


def find(settings, servers, text, more=lambda _c: ""):
    """The computers that have all of these words in their name, group, system or server: [Row]. It looks everywhere, whatever the place is.
    more: a function(computer) for what else there is to look through, such as the person's notes on it."""
    words = text.casefold().split()
    return [Row("computer", None, s["id"], named(c, servers[s["id"]].computers), int(c.on), 1, c) for s in settings if servers.get(s["id"]) for c in servers[s["id"]].computers
            if all(w in f"{c.name} {c.group} {c.system} {s['name']} {more(c)}".casefold() for w in words)]


def place_of(servers, sid, node):
    """Where a computer stands, for a list that has to go there. () when it is not known."""
    c = servers[sid].computer(node) if servers.get(sid) else None
    return (sid, c.group) if c else ()
