"""The rows with which Connect lets other computers call home: which MeshCentral server they shall call, and in which group they appear there. The page Connect and the page that
adds parts to connected computers both have them, so they are the same in both. What happens then is in mesh_agent.py."""
from . import connect

ROWS = "home_server", "home_group", "home_replace"      # they only matter with the tick


def add_rows(app, f):
    """Put the rows into a form. The tick is off until the person has set it once, because an agent gives a server full control of a computer."""
    names = [(s["id"], s["name"]) for s in app.cfg.get("mesh", ())]
    tick = f.check("mesh", connect.PIECES["mesh"].title, app.cfg.get("connect_home", False), connect.PIECES["mesh"].what)
    had = app.cfg.get("home_server")
    server = f.combo("home_server", "Your server", names or [("", "None yet. The button MeshCentral connects to one, or sets one up")], had if had in dict(names) else None)
    group = f.combo("home_group", "Group", [], app.cfg.get("home_group", ""), "Where the computers appear in the list MeshCentral. Type a new name to make a new group. Everybody who may use the group gets these computers.", free=True)
    f.check("home_replace", "Also take over computers that call another server", False, "A computer can call one server only. The other server then loses this one.")

    def groups(*_):
        """The groups of the chosen server. What was typed stays."""
        typed, at = group.get_child().get_text(), app.mesh_servers.get(f["home_server"])
        known = sorted({name for one, name in at.groups.items() if name and at.kinds.get(one, 2) == 2}, key=str.lower) if at else []
        group.remove_all()
        for name in known:
            group.append(name, name)
        group.get_child().set_text(typed or (known[0] if known else "virtual-virtman"))
    server.connect("changed", groups)
    groups()
    tick.connect("toggled", lambda _w: f.show_rows(f["mesh"], *ROWS))
    f.show_rows(f["mesh"], *ROWS)


def chosen(app, a):
    """What the person chose, from the form's answers: a mesh_agent.Home, None without the tick, or False when it can't work. Then the person has been told why."""
    app.cfg["connect_home"] = bool(a["mesh"])
    if not a["mesh"]:
        return None
    if not connect.mesh_agent:
        app.message("Calling home needs MeshCentral.", connect.NO_MESH)
        return False
    server = app.mesh_servers.get(a["home_server"])
    if not server or not server.connected:
        app.message("There is no connection to that MeshCentral server." if a["home_server"] else "virtual-virtman knows no MeshCentral server yet.",
                    "The button MeshCentral connects to it. Afterwards, add this again.")
        return False
    app.cfg.update(home_server=a["home_server"], home_group=a["home_group"])
    return connect.mesh_agent.Home(server, a["home_group"], a["home_replace"])
