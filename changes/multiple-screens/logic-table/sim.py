# Runs the program's own placement code over all cases, with stand-ins for monitors, VMs and windows
import sys, itertools, types
sys.path.insert(0, '/new')
import gi; [gi.require_version(n,'3.0') for n in ('Gdk','Gtk')]
from gi.repository import Gdk, Gtk
from virtmenu import spread, wall, wall_windows, wall_pages, screens, gpu, in_vm, displays, lend
from virtmenu.wall import Piece
U = gpu.URI; NS = types.SimpleNamespace
AREA = {'MAIN': (0, 1080, 1920, 1080), 'SECOND': (0, 0, 1920, 1080), 'THIRD': (1920, 0, 1920, 1080)}
class Loan:
    pictures = 1; f11 = None; why = ''
    def __init__(s, end): s.on = True; s.end = end
    def stop(s, why=''): s.on = False; s.end()
class W(wall_windows.Wall):
    windows_ok = {}
    def look(s): s.windows = {m: NS(source=x, pane=lambda: 1, leader=None, view=s.guests.get((m, x)), close_down=lambda: None, hide=lambda: None) for m, x in s.wanted}
    def rest_main(s): pass
    def end(s, *a, **k):
        for w in s.windows.values(): w.close_down = lambda: None
        super().end(*a, **k)
wall_windows.now_of = lambda *a: 0
wall_windows.GLib = NS(timeout_add=lambda *a: 0, source_remove=lambda t: None, idle_add=lambda f, *a: f(*a))
spread.GLib = NS(timeout_add=lambda *a: 0, timeout_add_seconds=lambda *a: 0, source_remove=lambda t: None, idle_add=lambda f, *a: f(*a))
screens_cls = next(c for c in vars(screens).values() if isinstance(c, type) and 'toggle_fullscreen' in vars(c))
class View(screens.ScreenView):
    pass
class App:
    closed = False; full = None; covers = False; lent_over = {}; show_first = False
    def __init__(s, mons, here, cards, now, full_on, way, viewed, disp, state):
        s.mons, s.herem, s.said, s.asked, s.msg, s.lent = mons, here, [], [], [], {}
        s.vms = {u: dict(uuid=u, name=u, state=state.get(u, 'running')) for u in ('A', 'B', 'O')}
        s.cfg = dict(full_on=full_on, spread={'A': 'here'} if way else {}, wall={'now': now}, lend_ok={}, mesh={})
        s.cards = cards
        s.lender = NS(guests={u: NS(monitors=[lend.Monitor(0,0,1920,1080,True,'DP-1','0472aaaa01010101','x')], lend=0) for _n, u in cards if s.vms[u]['state'] == 'running'})
        s.spread = spread.Spread.__new__(spread.Spread); sp = s.spread
        sp.app = s; sp.placed_for = {}; sp.known = {}; sp.elsewhere = {}; sp.loans = []; sp.missing = {}; sp.lent_to = None; sp.view = None; sp.windows = {}
        s.wall = W(s); s.wall.title_of = lambda x: x
        pane = {'direct': lambda: NS(share_out=1, alone=None, monitors=[1, 0], heads=[NS(index=0, shape=lambda: 1)], order=lambda: [0], stands=lambda: {}),
                'vnc': lambda: NS(), 'spice': lambda: displays.SpicePane.__new__(displays.SpicePane), 'rdp': lambda: NS(spread_over=1)}[disp]()
        s.view = View.__new__(View); s.view.node = f'{"spiceview" if disp == "spice" else "screen"}|{U}|{viewed}'; s.view.title = viewed; s.view.pane = pane
        s.current = s.view.node; s.pages = []
    vm = lambda s, uri, u: s.vms.get(u)
    visible_view = lambda s: s.view
    covers_all = lambda s: s.covers
    def fullscreen(s): s.covers = True
    def leave_full(s, why): s.covers = False
    def fill(s, v): s.covers = True
    say = lambda s, t: s.said.append(t)
    def ask(s, t, *a, **k): s.asked.append(t); return False
    message = lambda s, t, *a, **k: s.msg.append(t)
    show_tab = present_with_time = save = start_lending = lambda s, *a: None
    in_vm_address = lambda s, u: u
    host_of = lambda s, u: U
    wall_order = lambda s, u: [0]
    card_why = lambda s, o: ''
    cards_of_vms = lambda s: s.cards
    wall_guests = lambda s: {u: g.monitors for u, g in s.lender.guests.items()}
    def get_display(s): return NS(flush=lambda: None)
    def wall_pieces(s):
        return [Piece(m, m, AREA[m][:2], (1920, 1080), m, None, None) for m in s.mons] + [Piece(n, n, (9000, 0), (1920, 1080), '', u, 0 if s.vms[u]['state'] == 'running' else None) for n, u in s.cards]
    def wall_keep(s, k): s.cfg['wall'] = k
    def lend_now(s, owner, name, n, m, what, screen=None, again=False, told=False):
        old = s.lent.get((owner, n))
        l = Loan(lambda: s.lent.pop((owner, n), None) if s.lent.get((owner, n), (0, 0))[1] is l else None)
        s.lent[owner, n] = what, l
        if old: old[1].on = False; old[1].why = lend.ALREADY
        return l
    def go(s, page):
        s.pages.append(page)
        if s.show_first:
            s.show_first = False; s.wall.aside.clear(); found = s.wall_pieces(); ch = wall.shown(s.cfg['wall'], found); w, l = wall.plan(found, ch)
            if not w and not l: s.said.append('Nothing is chosen yet, so every monitor stays as it is.'); s.wall.end(quiet=True); return
            s.cfg['wall'] = {**s.cfg['wall'], 'auto': None}; s.said += s.wall.show(w, l)
    set_screens = wall_pages.WallPages.set_screens
    set_unassigned = wall_pages.WallPages.set_unassigned
    toggle_fullscreen = screens_cls.toggle_fullscreen
    def state(s):
        out = {m: x.split('|')[2] + (' (over ' + s.wall.under[m].split('|')[2] + ')' if m in s.wall.under else '') for m, x in s.wall.wanted}
        out.update({f'card:{o}': w.split('|')[2] if '|' in w else w for (o, n), (w, l) in s.lent.items() if l.on})
        if s.covers: out['VIRTMENU@' + s.herem] = s.view.title + ' fills the main window'
        return out
in_vm.SHOWN_IN = None
def mk(**k):
    d = dict(mons=['MAIN', 'SECOND'], here='MAIN', cards=[], now={}, full_on={}, way=False, viewed='A', disp='direct', state={}); d.update(k)
    a = App(**d)
    spread.monitors_of = wall_windows.monitors_of = lambda _d: {m: (i, AREA[m]) for i, m in enumerate(a.mons)}
    a.spread.main_of_all = lambda ms: 'MAIN' if 'MAIN' in ms else None
    a.spread.main_monitor = lambda: a.herem
    return a
S = lambda u, n='': f'vm|{U}|{u}|{n}'
def go(a, act):
    n = (len(a.said), len(a.asked), len(a.msg))
    try: a.toggle_fullscreen() if act == 'FS' else a.set_screens()
    except Exception as e:
        import traceback; tb = traceback.extract_tb(e.__traceback__)[-1]; return f'!! {type(e).__name__} {e} {tb.name}:{tb.lineno}'
    a.wall.next = 0; a.wall.renew()      # one look later, as the timer does
    return a.state(), 'SAID ' + ' / '.join(a.said[n[0]:]) if a.said[n[0]:] else '', 'ASKED ' + a.asked[-1] if len(a.asked) > n[1] else '', 'MSG ' + a.msg[-1] if len(a.msg) > n[2] else ''
