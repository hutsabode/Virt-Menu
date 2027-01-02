// The part of "Move Programs" that runs inside GNOME.
//
// On Wayland no program can see or move the windows of others. Only the desktop itself can, and a small extension like this one is GNOME's way to ask it. So this file does
// as little as possible: it lists the windows, it puts one where it is told, and it does the same with the mouse pointer. Everything else, such as which monitor is meant, is decided in virtmenu/programs.py.
//
// It also looks after the extra monitors that virtual-virtman shows on a VM's monitor, see Lent below and virtmenu/desk_more.py.
//
// It answers on the session bus, which only the programs of the person who is signed in can reach. Flatpak and Snap programs can't, unless they may talk to GNOME itself.
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Shell from 'gi://Shell';
import Meta from 'gi://Meta';
import St from 'gi://St';
import * as BoxPointer from 'resource:///org/gnome/shell/ui/boxpointer.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

let nextId = 0xf0000000;                        // for what is no window, see _each()
const PATH = '/org/virtmenu/Windows';
const FACE = `<node><interface name="org.virtmenu.Windows">
  <method name="List"><arg type="s" direction="out" name="json"/></method>
  <method name="Place">
    <arg type="u" direction="in" name="id"/>
    <arg type="i" direction="in" name="x"/><arg type="i" direction="in" name="y"/>
    <arg type="i" direction="in" name="width"/><arg type="i" direction="in" name="height"/>
    <arg type="b" direction="out" name="found"/>
  </method>
  <method name="Snap">
    <arg type="u" direction="in" name="id"/>
    <arg type="i" direction="in" name="x"/><arg type="i" direction="in" name="y"/>
    <arg type="i" direction="in" name="width"/><arg type="i" direction="in" name="height"/>
    <arg type="b" direction="out" name="found"/>
  </method>
  <method name="Pointer"><arg type="i" direction="out" name="x"/><arg type="i" direction="out" name="y"/></method>
  <method name="Point"><arg type="i" direction="in" name="x"/><arg type="i" direction="in" name="y"/></method>
  <method name="Lend"><arg type="s" direction="in" name="monitor"/><arg type="b" direction="in" name="around"/><arg type="b" direction="out" name="found"/></method>
  <method name="Away"><arg type="s" direction="in" name="monitor"/><arg type="b" direction="in" name="away"/><arg type="b" direction="out" name="found"/></method>
  <method name="Covers"><arg type="s" direction="in" name="monitor"/><arg type="b" direction="in" name="behind"/><arg type="a(iiii)" direction="in" name="places"/></method>
  <method name="Keys"><arg type="s" direction="in" name="monitor"/><arg type="b" direction="in" name="there"/><arg type="b" direction="out" name="found"/></method>
  <method name="Act"><arg type="s" direction="in" name="monitor"/><arg type="u" direction="in" name="id"/><arg type="s" direction="in" name="what"/><arg type="(iiii)" direction="in" name="place"/></method>
  <signal name="Front"><arg type="s" name="monitor"/></signal>
  <method name="Return"><arg type="s" direction="in" name="monitor"/></method>
  <method name="Hold"><arg type="as" direction="in" name="monitors"/><arg type="b" direction="out" name="held"/></method>
  <method name="Release"/>
  <method name="Kept"><arg type="s" direction="out" name="json"/></method>
  <method name="Pointers"><arg type="b" direction="out" name="known"/></method>
  <signal name="Pointer"><arg type="s" name="monitor"/><arg type="b" name="there"/><arg type="d" name="x"/><arg type="d" name="y"/></signal>
  <signal name="Shape"><arg type="s" name="monitor"/><arg type="ay" name="png"/><arg type="d" name="x"/><arg type="d" name="y"/><arg type="d" name="scale"/></signal>
  <signal name="Parts"><arg type="s" name="monitor"/><arg type="s" name="json"/></signal>
  <signal name="Drag"><arg type="s" name="monitor"/><arg type="b" name="on"/><arg type="i" name="x"/><arg type="i" name="y"/><arg type="i" name="width"/><arg type="i" name="height"/>
    <arg type="i" name="wide"/><arg type="i" name="high"/><arg type="x" name="time"/></signal>
  <signal name="Input"><arg type="s" name="monitor"/><arg type="u" name="kind"/><arg type="i" name="a"/><arg type="i" name="b"/></signal>
</interface></node>`;

// Keys by Linux' own numbers, for the shortcuts that go to the VM, see Lent.takes()
const ESC = 1, BACKSPACE = 14, TAB = 15, L = 38, GRAVE = 41, PRINT = 99, DELETE = 111;
const F_KEYS = new Set([59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 87, 88]);
const CTRL = 29, SHIFT = 42, ALT = 56, SUPER = 125;
const SUPERS = Clutter.ModifierType.SUPER_MASK | Clutter.ModifierType.MOD4_MASK;      // GNOME gives one or both
const TWIN = {97: CTRL, 54: SHIFT, 100: ALT, 126: SUPER};      // the right one of each pair, and its left one

// The windows that a person would call one: no menus, tooltips, docks or the desktop's icons. Dialogs go with the window that they belong to.
function usual() {
    return global.get_window_actors().map(a => a.meta_window)
        .filter(w => w && !w.is_skip_taskbar() && !w.is_override_redirect() && !w.get_transient_for() &&
                     [Meta.WindowType.NORMAL, Meta.WindowType.DIALOG, Meta.WindowType.MODAL_DIALOG, Meta.WindowType.UTILITY].includes(w.get_window_type()));
}

// GNOME 49 gave these functions other names and arguments, so both kinds are tried.
function maximized(w) {
    return w.is_maximized ? w.is_maximized() : w.get_maximized() === Meta.MaximizeFlags.BOTH;
}

function setMaximized(w, on) {
    if (w.set_maximize_flags)
        on ? w.maximize() : w.unmaximize();
    else
        on ? w.maximize(Meta.MaximizeFlags.BOTH) : w.unmaximize(Meta.MaximizeFlags.BOTH);
}

// Whether a grab moves a window. The others change its size: those name an edge (0xf000), or are begun with a key before one is chosen (0x200). See MetaGrabOp in GNOME's meta-enums.h.
function moves(op) {
    return (op & 1) === 1 && !(op & 0xf200);
}

// The kinds of Input, as virtmenu/picture_memory.py counts them
const MOVE_TO = 1, BUTTON = 3, WHEEL = 4, KEY = 5;
const DRAG_TO = 101, DROP = 102;                // a drag with this computer's mouse, see _along()
const CALM = 4;                                 // ms between two places of the pointer that are told. A quick mouse has a thousand a second, and no monitor shows more than this
const NOTCH = 120;                              // one click of the wheel

// One extra monitor whose picture goes to a VM's monitor.
//
// GNOME has a graphics card draw the pointer, and that leaves this picture as it is: with only the mouse moving there was no new picture, and so no pointer on the VM's monitor. A
// new picture for each move would be slow. So the pointer goes by itself: where it is, and once for each shape what it looks like. The helper in the VM draws it.
//
// "around" means that the VM's own desktop stays visible around the programs. The VM's helper then covers its monitor only where a window is, and this says where that is. What
// the mouse and the keys do beside the windows belongs to the VM. A black layer, right above the wallpaper, takes both and sends them there. It is black because the round corners of a
// window have the color of what is beneath, and the helper finds them by it.
class Lent {
    constructor(owner, to, name, around) {
        this.name = name;
        this._owner = owner;
        this._to = to;                          // the program on the bus that asked for it. Nobody else is told, because keys are among it
        this._said = null;
        this._keys = new Set();                 // what is down in the VM
        this._buttons = new Set();
        this._wheel = [0, 0];
        this._tracker = global.backend.get_cursor_tracker?.() ?? Meta.CursorTracker.get_for_display(global.display);
        this._ids = [
            [this._tracker, this._tracker.connect('position-invalidated', () => this._pointed())],
            [this._tracker, this._tracker.connect('cursor-changed', () => this._shaped())],
            [this._tracker, this._tracker.connect('visibility-changed', () => this._pointed())]];
        this._there = null;                     // where the pointer was told to be last
        this._timer = 0;
        this._shape = 0;                        // the number of the newest shape. Drawing one takes a moment, and an older one must not come after it
        this.keysThere = false;                 // whether the desktop's shortcuts go to the VM while the mouse is here, see takes()
        this.away = false;                      // whether new windows shall not open here, see _new()
        this._ids.push([global.display, global.display.connect('window-created', (_display, w) => this._new(w))]);
        this._drag = null;                      // the window that somebody drags now
        this._dragSaid = null;
        this._ids.push([global.display, global.display.connect('grab-op-begin', (_display, w, op) => {
            this._drag = moves(op) ? w : null;
            this._tellDrag();
        })], [global.display, global.display.connect('grab-op-end', () => {
            // A key ends a drag only to give it up. Then nothing is dropped, and the VM hears from the list of programs that it is over
            if (this._along(global.get_pointer()) && Clutter.get_current_event()?.type() !== Clutter.EventType.KEY_PRESS)
                this._send(DROP, 0, 0);
            this._drag = null;
            this._tellDrag();
        })], [global.stage, global.stage.connect('before-paint', () => this._tellDrag())]);
        this._tellDrag();                       // so that virtual-virtman knows that this extension can tell
        this._shaped();
        this._pointed();
        if (!around)
            return;
        this._covers = [];                      // one invisible layer for each window of the VM that is in front of the programs here, see covers()
        this._raised = [];
        this._ids.push([global.display, global.display.connect('notify::focus-window', () => this._front(global.display.focus_window))]);
        this._ids.push([global.display, global.display.connect('window-entered-monitor', (_display, _n, w) => this._front(w))]);     // dragged there from another monitor
        this._layer = new St.Widget({reactive: true, can_focus: true, style: 'background-color: #000000;', name: 'virtual-virtman'});
        this._layer.connect('event', (_actor, event) => this._heard(event));
        this._layer.connect('key-focus-out', () => this._letGo());
        global.window_group.add_child(this._layer);
        this._ids.push([global.stage, global.stage.connect('before-paint', () => this.tell())],
            [global.display, global.display.connect('restacked', () => this._settle())],
            [Main.layoutManager, Main.layoutManager.connect('monitors-changed', () => this._settle())]);
        this._settle();
        this.tell();
    }

    destroy() {
        this._letGo();
        if (this._timer)
            GLib.source_remove(this._timer);
        this._timer = 0;
        this._shape = -1;
        for (const [what, id] of this._ids)
            what.disconnect(id);
        if (this._layer)
            this.covers(false, []);
        for (const cover of this._covers ?? [])
            cover.destroy();
        this._covers = null;
        this._layer?.destroy();
        this._layer = null;
    }

    // Where the monitor stands now, or null while GNOME arranges them.
    get place() {
        const manager = global.backend.get_monitor_manager();
        const n = manager.get_monitor_for_connector(this.name);
        return n < 0 ? null : global.display.get_monitor_geometry(n);
    }

    get _scale() {
        const n = global.backend.get_monitor_manager().get_monitor_for_connector(this.name);
        return n < 0 ? 1 : global.display.get_monitor_scale(n);
    }

    // The pointer has moved. It is told at once, and then again after CALM if it has moved on by then.
    _pointed() {
        if (this._timer)
            return;
        this._tellPointer();
        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, CALM, () => {
            this._timer = 0;
            if (this._tellPointer())
                this._pointed();
            return GLib.SOURCE_REMOVE;
        });
    }

    // Whether somebody drags a window with the mouse, and the mouse is on this monitor.
    get _dragsHere() {
        const at = this.place, [x, y, state] = global.get_pointer();
        return !!(this._drag && at && state & Clutter.ModifierType.BUTTON1_MASK) && x >= at.x && y >= at.y && x < at.x + at.width && y < at.y + at.height;
    }

    // While a window is dragged on this monitor, the VM's own mouse goes along. Windows then moves its window for the same program at the same time, and offers its snap layouts for it. GNOME's
    // drag goes on as always, so nothing changes when Windows doesn't take part. If Windows snaps the window in the end, act() hears of its place. Returns whether the mouse is here with a window.
    _along([x, y]) {
        const at = this.place;
        if (!this._drag || !at || x < at.x || y < at.y || x >= at.x + at.width || y >= at.y + at.height)
            return false;
        this._send(DRAG_TO, (x - at.x) * this._scale, (y - at.y) * this._scale);
        return true;
    }

    // Returns whether there was something new to tell.
    _tellPointer() {
        const at = this.place;
        if (!at)
            return false;
        const [x, y] = global.get_pointer();
        this._along([x, y]);
        const there = x >= at.x && y >= at.y && x < at.x + at.width && y < at.y + at.height && this._tracker.get_pointer_visible();
        const now = there ? [true, x - at.x, y - at.y] : [false, 0, 0], text = now.join();
        if (text === this._there)
            return false;
        this._there = text;
        this._owner.emit(this._to, 'Pointer', '(sbdd)', [this.name, ...now]);
        return true;
    }

    // The pointer looks different now, such as an arrow that became a hand. Its picture goes out as a PNG, which GNOME's own screenshots have a function for.
    _shaped() {
        const sprite = this._tracker.get_sprite(), number = ++this._shape;
        if (!sprite)
            return;
        const [x, y] = this._tracker.get_hot(), scale = this._tracker.get_scale?.() ?? 1;
        const stream = Gio.MemoryOutputStream.new_resizable();
        try {
            Shell.Screenshot.composite_to_stream(sprite, 0, 0, sprite.get_width(), sprite.get_height(), 1, null, 0, 0, 1, stream, (_what, result) => {
                try {
                    Shell.Screenshot.composite_to_stream_finish(result);
                    stream.close(null);
                    if (number === this._shape)
                        this._owner.emit(this._to, 'Shape', '(sayddd)', [this.name, stream.steal_as_bytes().toArray(), x, y, scale * this._scale]);
                } catch (e) {
                    logError(e, 'virtual-virtman: the shape of the pointer');
                }
            });
        } catch (e) {
            logError(e, 'virtual-virtman: the shape of the pointer');
        }
    }

    // The layer goes above the wallpaper and above windows that belong to the desktop itself, such as the one with Ubuntu's icons, and below all others.
    _settle() {
        const at = this.place;
        this._layer.visible = !!at;
        if (!at)
            return;
        this._layer.set_position(at.x, at.y);
        this._layer.set_size(at.width, at.height);
        this._cover();
        let below = Main.layoutManager._backgroundGroup;
        for (const child of global.window_group.get_children()) {
            if (child instanceof Meta.WindowActor && child.meta_window?.get_window_type() === Meta.WindowType.DESKTOP)
                below = child;
        }
        if (below?.get_parent() === global.window_group)
            global.window_group.set_child_above_sibling(this._layer, below);
        else
            global.window_group.set_child_below_sibling(this._layer, null);
    }

    // In the VM, windows of its own were clicked and are in front of the programs. GNOME knows nothing of them, so the mouse would still reach the programs there. An invisible layer over each of
    // those places takes it and sends it to the VM. behind: false when the programs are in front again.
    covers(behind, places) {
        if (!this._layer)
            return;
        while (this._covers.length < places.length) {
            // AmigaGadget finds these layers by this name, to leave the mouse to the VM's windows. Both have to change it together
            const cover = new St.Widget({reactive: true, visible: false, name: 'virtual-virtman cover'});
            cover.connect('event', (_actor, event) => this._heard(event));
            global.window_group.add_child(cover);
            this._covers.push(cover);
        }
        this._places = places;
        this._cover();
        // A click on a program that has the keys already changes nothing for GNOME except that the window is raised once more
        for (const [w, id] of this._raised)
            w.disconnect(id);
        this._raised = behind ? usual().map(w => [w, w.connect('raised', () => this._front(w))]) : [];
        this._behind = behind;
    }

    _cover() {
        const at = this.place;
        this._covers.forEach((cover, i) => {
            const [x, y, w, h] = this._places?.[i] ?? [];
            cover.visible = !!at && w > 0;
            if (!cover.visible)
                return;
            cover.set_position(at.x + x, at.y + y);
            cover.set_size(w, h);
            global.window_group.set_child_above_sibling(cover, null);
        });
    }

    // Somebody chose a program on this monitor here, so it comes in front of the VM's windows, too.
    _front(w) {
        const n = global.backend.get_monitor_manager().get_monitor_for_connector(this.name);
        if (this._behind && w && n >= 0 && w.get_monitor() === n)
            this._owner.emit(this._to, 'Front', '(s)', [this.name]);
    }

    // Everything that a program shows there now: windows, menus, tooltips and what is being dragged by them. GNOME's own menu of a window counts, too. Not the wallpaper, the panel or the dock.
    _parts(at) {
        const out = [];
        const add = (x, y, w, h, round) => {
            const left = Math.max(x, at.x), top = Math.max(y, at.y), right = Math.min(x + w, at.x + at.width), bottom = Math.min(y + h, at.y + at.height);
            if (right > left && bottom > top)
                out.push([left - at.x, top - at.y, right - left, bottom - top, round]);
        };
        const now = global.workspace_manager.get_active_workspace();
        for (const actor of global.get_window_actors()) {
            const w = actor.meta_window;
            if (!w || w.minimized || !w.located_on_workspace(now) || !actor.visible || [Meta.WindowType.DESKTOP, Meta.WindowType.DOCK].includes(w.get_window_type()))
                continue;
            const r = w.get_frame_rect();
            add(r.x, r.y, r.width, r.height, maximized(w) || w.is_fullscreen() ? 0 : 1);
        }
        for (const actor of Main.layoutManager.uiGroup.get_children()) {
            if (actor instanceof BoxPointer.BoxPointer && actor.visible) {
                const [x, y] = actor.get_transformed_position(), [w, h] = actor.get_transformed_size();
                add(Math.floor(x), Math.floor(y), Math.ceil(w), Math.ceil(h), 1);
            }
        }
        return out;
    }

    // The same, but each one by itself and also where it goes beyond the monitor's edge: [id, [x, y, width, height], flags, title], the lowest one first. In the VM each gets a window of its own.
    // The flags are PROGRAM_* in helper/show.h. A minimized program has to stay in the VM's taskbar, or nobody there could bring it back.
    _each(at) {
        const out = [], here = this._dragsHere, now = global.workspace_manager.get_active_workspace(), focus = global.display.focus_window, manager = global.backend.get_monitor_manager();
        const mine = manager.get_monitor_for_connector(this.name);
        const [right, bottom] = [at.x + at.width, at.y + at.height];
        for (const actor of global.get_window_actors()) {
            const w = actor.meta_window, type = w?.get_window_type();
            if (!w || !w.located_on_workspace(now) || [Meta.WindowType.DESKTOP, Meta.WindowType.DOCK].includes(type) || (w.minimized ? w.get_monitor() !== mine : !actor.visible))
                continue;
            const r = w.get_frame_rect();
            if (!w.minimized && (r.x >= right || r.y >= bottom || r.x + r.width <= at.x || r.y + r.height <= at.y))
                continue;
            const usual = [Meta.WindowType.NORMAL, Meta.WindowType.DIALOG, Meta.WindowType.UTILITY].includes(type) && !w.is_override_redirect();
            out.push([w.get_id(), [r.x - at.x, r.y - at.y, r.width, r.height],
                (maximized(w) || w.is_fullscreen() ? 0 : 1) | (usual && !w.is_skip_taskbar() ? 2 : 0) | (w.minimized ? 4 : 0) | (w === focus ? 8 : 0) | (w === this._drag ? here ? 48 : 16 : 0), w.get_title() ?? '']);
        }
        for (const actor of Main.layoutManager.uiGroup.get_children()) {
            if (actor instanceof BoxPointer.BoxPointer && actor.visible) {          // GNOME's own menu of a window. It has no number, so it gets one that no window has
                const [x, y] = actor.get_transformed_position().map(Math.floor), [w, h] = actor.get_transformed_size().map(Math.ceil);
                if (w > 0 && h > 0 && x < right && y < bottom && x + w > at.x && y + h > at.y)
                    out.push([actor._virtmenuId ??= nextId++, [x - at.x, y - at.y, w, h], 1, '']);
            }
        }
        return out;
    }

    // Somebody in the VM did this to the window of a program. The program does the same here.
    act(id, what, [x, y, width, height]) {
        const w = global.get_window_actors().map(actor => actor.meta_window).find(one => one?.get_id() === id), at = this.place, time = global.get_current_time();
        if (!w || !at)
            return;
        switch (what) {
        case 'place':
        case 'move': {
            const r = w.get_frame_rect();       // "move" leaves the size alone, because the VM knows only what of the window lies on its monitor
            this._owner.Snap(id, at.x + x, at.y + y, what === 'move' ? r.width : width, what === 'move' ? r.height : height);
            break;
        }
        case 'front': w.activate(time); break;
        case 'close': w.delete(time); break;
        case 'small': w.minimize(); break;
        case 'back': w.unminimize(); w.activate(time); break;
        case 'large': setMaximized(w, !maximized(w)); break;
        }
    }

    // GNOME opens a new window where the mouse is, so also on this monitor. When the person doesn't want that, it goes to one of the computer's own monitors as soon as it has a place. A
    // dialog stays with its window, and what is moved here later, by hand or by virtual-virtman, isn't new.
    _new(w) {
        if (!this.away || w.get_transient_for() || w.is_override_redirect() || ![Meta.WindowType.NORMAL, Meta.WindowType.UTILITY].includes(w.get_window_type()))
            return;
        const since = GLib.get_monotonic_time(), id = w.connect('shown', () => {
            w.disconnect(id);
            if (GLib.get_monotonic_time() - since > 5000000)
                return;                         // GNOME didn't say it when the window opened, but now that it comes back after it was minimized. It isn't new any more, and stays where it was
            const n = global.backend.get_monitor_manager().get_monitor_for_connector(this.name), home = this._owner.home();
            if (this.away && n >= 0 && home >= 0 && w.get_monitor() === n)
                w.move_to_monitor(home);
        });
    }

    // Where the dragged window is, seen from this monitor, also when it is still on another one. The time goes with it, because a picture from before shows the window elsewhere.
    _tellDrag() {
        const at = this.place;
        if (!at)
            return;
        const r = this._drag?.get_frame_rect();
        const now = r ? [true, r.x - at.x, r.y - at.y, r.width, r.height, at.width, at.height] : [false, 0, 0, 0, 0, at.width, at.height], text = now.join();
        if (text === this._dragSaid)
            return;
        this._dragSaid = text;
        this._owner.emit(this._to, 'Drag', '(sbiiiiiix)', [this.name, ...now, GLib.get_monotonic_time()]);
    }

    // How many programs belong to this monitor, also those that are minimized. With none left, the monitor can go back to its VM.
    _count() {
        const n = global.backend.get_monitor_manager().get_monitor_for_connector(this.name);
        return usual().filter(w => w.get_monitor() === n).length;
    }

    // Before each picture, because then what is said here arrives before it. In the overview the windows are small and elsewhere, so nothing new is shown until it closes.
    tell() {
        const at = this.place;
        if (!at)
            return;
        const text = JSON.stringify(Main.overview.visible ? {wait: true} : {size: [at.width, at.height], parts: this._parts(at), each: this._each(at), windows: this._count()});
        if (text !== this._said) {
            this._said = text;
            this._owner.emit(this._to, 'Parts', '(ss)', [this.name, text]);
        }
    }

    _send(kind, a, b) {
        this._owner.emit(this._to, 'Input', '(suii)', [this.name, kind, Math.round(a), Math.round(b)]);
    }

    _goTo(event) {
        const at = this.place;
        if (!at)
            return;
        const [x, y] = event ? event.get_coords() : global.get_pointer();
        if (x < at.x || y < at.y || x >= at.x + at.width || y >= at.y + at.height)
            return;                             // it went on to another monitor, or something is dragged beyond the edge
        this._send(MOVE_TO, (x - at.x) * this._scale, (y - at.y) * this._scale);
    }

    // Nothing may stay down in the VM when the keys go somewhere else.
    _letGo() {
        for (const key of this._keys)
            this._send(KEY, key, 0);
        this._keys.clear();
        for (const button of this._buttons)
            this._send(BUTTON, button, 0);
        this._buttons.clear();
    }

    // GNOME found a shortcut of its own, such as Alt+Tab, and asks whether it shall act on it. True: no, because the mouse is on this monitor, so it belongs to the VM.
    //
    // While the VM has the keyboard, every shortcut is its own, and the key then comes to _heard() like any other. While one of our programs here has it, the program keeps what is meant for its
    // window, such as Alt+F4, which would else close something in the VM that nobody sees. Then only the shortcuts of _forDesktop() go to the VM, and with them the whole keyboard: Alt+Tab goes
    // on with more presses of Tab and ends with letting go of Alt, and all of that has to arrive there. A click on the program brings the keyboard back.
    takes(binding) {
        const at = this.place, event = Clutter.get_current_event();
        // In the overview, a menu or GNOME's own switcher, the keys belong to that
        if (!this.keysThere || !this._layer || !at || !event || Main.actionMode !== Shell.ActionMode.NORMAL)
            return false;
        const [x, y] = global.get_pointer();
        if (x < at.x || y < at.y || x >= at.x + at.width || y >= at.y + at.height)
            return false;
        const key = event.get_key_code() - 8, down = event.type() === Clutter.EventType.KEY_PRESS, has = global.stage.key_focus === this._layer;
        const state = event.get_state(), sign = event.get_key_symbol();
        // The Super key by itself. GNOME decides about it when it is let go, and keeps that event for itself, so it never comes to _heard()
        if (binding.get_name() === 'overlay-key') {
            if (!has) {
                this._layer.grab_key_focus();
                this._press(SUPER);
            }
            this._release(key);
            return true;
        }
        // The keys for loudness, brightness and the like are this computer's. So is Super+L, because Windows doesn't let any program press that one, and then nothing would be locked
        if (sign >= 0x1008ff00 && sign <= 0x1008ffff || sign >= 0x10081000 && sign <= 0x10081fff || key === L && state & SUPERS)
            return false;
        // Ctrl+Print and Ctrl+Shift+Print are All Shot's: a picture or a video of all screens at once. They are needed just when the mouse is at the VM, for what is only to be seen while it rests there
        if (key === PRINT && state & Clutter.ModifierType.CONTROL_MASK)
            return false;
        if (has)
            return true;
        if (!down || !this._forDesktop(key, state))
            return false;
        this._layer.grab_key_focus();
        // The program had these until now, so the VM doesn't know that they are down
        for (const [bit, one] of [[Clutter.ModifierType.CONTROL_MASK, CTRL], [Clutter.ModifierType.MOD1_MASK, ALT], [Clutter.ModifierType.SHIFT_MASK, SHIFT], [SUPERS, SUPER]]) {
            if (state & bit)
                this._press(one);
        }
        return true;                            // GNOME goes on with the event, and by now that leads to _heard()
    }

    // The shortcuts that are about the whole desktop and not about one window: switching windows, and all that Send Key has, see KEYS in virtmenu/displays.py.
    _forDesktop(key, state) {
        const ctrl = state & Clutter.ModifierType.CONTROL_MASK, alt = state & Clutter.ModifierType.MOD1_MASK;
        if (key === PRINT)
            return true;
        if (ctrl && alt)
            return key === DELETE || key === BACKSPACE || F_KEYS.has(key);
        return !!alt && [TAB, ESC, GRAVE].includes(key) || !!(state & SUPERS) && key === TAB;
    }

    _press(key) {
        this._keys.add(key);
        this._send(KEY, key, 1);
    }

    // The right Alt can end what was sent as the left one, see takes(). Returns whether the key was down there.
    _release(key) {
        const one = this._keys.has(key) ? key : TWIN[key];
        if (!this._keys.delete(one))
            return false;
        this._send(KEY, one, 0);
        return true;
    }

    // The mouse and the keys beside the windows. GNOME's own shortcuts come here only when takes() has said so.
    _heard(event) {
        const type = event.type();
        switch (type) {
        case Clutter.EventType.MOTION:
            this._goTo(event);
            return Clutter.EVENT_STOP;
        case Clutter.EventType.LEAVE:
            this._goTo(null);                   // onto the window, where the VM shows no pointer of its own. Otherwise there would be a second one beside it
            return Clutter.EVENT_PROPAGATE;
        case Clutter.EventType.BUTTON_PRESS:
        case Clutter.EventType.BUTTON_RELEASE: {
            const down = type === Clutter.EventType.BUTTON_PRESS, number = event.get_button(), button = number > 7 ? number - 4 : number;
            if (button < 1 || button > 5)
                return Clutter.EVENT_STOP;
            if (down) {
                this._buttons.add(button);
                this._layer.grab_key_focus();   // from now on, the keys go to the VM
            } else if (!this._buttons.delete(button)) {
                return Clutter.EVENT_STOP;
            }
            this._goTo(event);
            this._send(BUTTON, button, down ? 1 : 0);
            return Clutter.EVENT_STOP;
        }
        case Clutter.EventType.SCROLL: {
            if (event.is_pointer_emulated?.())  // the same turn comes twice, once in steps for those who want no parts of one
                return Clutter.EVENT_STOP;
            const how = event.get_scroll_direction();
            const [right, down] = how === Clutter.ScrollDirection.SMOOTH ? event.get_scroll_delta()
                : {[Clutter.ScrollDirection.UP]: [0, -1], [Clutter.ScrollDirection.DOWN]: [0, 1], [Clutter.ScrollDirection.LEFT]: [-1, 0], [Clutter.ScrollDirection.RIGHT]: [1, 0]}[how];
            // Whole notches only, which every program in a VM understands. What is left over counts for the next one
            this._wheel[0] -= down * NOTCH;
            this._wheel[1] += right * NOTCH;
            for (const i of [0, 1]) {
                const notches = Math.trunc(Math.round(this._wheel[i]) / NOTCH);
                if (notches)
                    this._send(WHEEL, i ? 0 : notches * NOTCH, i ? notches * NOTCH : 0);
                this._wheel[i] -= notches * NOTCH;
            }
            return Clutter.EVENT_STOP;
        }
        case Clutter.EventType.KEY_PRESS:
        case Clutter.EventType.KEY_RELEASE: {
            const key = event.get_key_code() - 8, down = type === Clutter.EventType.KEY_PRESS;      // X counts keys from 8 on, and Linux from 0
            if (key > 0)
                down ? this._press(key) : this._release(key);
            return Clutter.EVENT_STOP;
        }
        }
        return Clutter.EVENT_PROPAGATE;
    }
}

// A still picture over each of the computer's own monitors while an extra one comes or goes.
//
// GNOME then puts all monitors into one row, and virtual-virtman puts them back to where they belong. On the way windows can be on the wrong monitor for a moment, mostly maximized ones, and the
// person sees what belongs on one screen flash up on another. So each monitor keeps the picture that it had, wherever GNOME counts it meanwhile, until all is in its place.
//
// It must never stay: a picture that doesn't change looks like a computer that hangs. So it goes by itself after HOLD, and also with the program that asked for it. The mouse and the keys go
// through it, and GNOME draws the pointer above it.
const HOLD = 3000;                              // ms at most. The change usually takes half a second
class Still {
    constructor(names) {
        this._manager = global.backend.get_monitor_manager();
        this._covers = [];                      // [name of the monitor, the picture over it]
        try {
            for (const name of names) {
                const n = this._manager.get_monitor_for_connector(name);
                if (n < 0)
                    continue;
                const at = global.display.get_monitor_geometry(n);
                this._covers.push([name, new Clutter.Actor({content: Still._picture(at, global.display.get_monitor_scale(n)), reactive: false, name: 'virtual-virtman still'})]);
            }
            // GNOME makes its hot corners anew and moves the pointer when the monitors change, which can put it into such a corner: then the overview opens though nobody asked for it
            Main.overview.shouldToggleByCornerOrButton = () => false;
            Still._direct(false);
            this._drawn = true;
            for (const [, cover] of this._covers)      // only now, or the second picture could have the first one in it
                global.stage.add_child(cover);
            this._follow();
            this._id = this._manager.connect('monitors-changed', () => this._follow());
        } catch (e) {
            this.destroy();                     // whoever asked never gets this object, so nobody else could take away what is there already
            throw e;
        }
    }

    // Whether a window in full screen may go to the monitor without GNOME drawing it. Then nothing that GNOME puts above it would show.
    static _direct(may) {
        if (global.compositor?.disable_unredirect)
            may ? global.compositor.enable_unredirect() : global.compositor.disable_unredirect();
        else                                    // before GNOME 48
            may ? Meta.enable_unredirect_for_display(global.display) : Meta.disable_unredirect_for_display(global.display);
    }

    // What this part of the desktop looks like now, without the pointer.
    static _picture(at, scale) {
        const flags = Clutter.PaintFlag.NO_CURSORS | Clutter.PaintFlag.CLEAR;
        try {
            return global.stage.paint_to_content(at, scale, null, flags);
        } catch {                               // before GNOME 48 there was no kind of colors to name
            return global.stage.paint_to_content(at, scale, flags);
        }
    }

    // Each picture goes along with its own monitor.
    _follow() {
        for (const [name, cover] of this._covers) {
            const n = this._manager.get_monitor_for_connector(name);
            cover.visible = n >= 0;
            if (n < 0)
                continue;
            const at = global.display.get_monitor_geometry(n);
            cover.set_position(at.x, at.y);
            cover.set_size(at.width, at.height);
            global.stage.set_child_above_sibling(cover, null);
        }
    }

    // Also of one that was only half made, so each step asks whether there is something to undo.
    destroy() {
        if (this._id)
            this._manager.disconnect(this._id);
        this._id = 0;
        delete Main.overview.shouldToggleByCornerOrButton;      // GNOME's own one is under ours, in its class
        if (this._drawn)                        // GNOME counts these, so only as often as it was asked for
            Still._direct(true);
        this._drawn = false;
        for (const [, cover] of this._covers)
            cover.destroy();
        this._covers = [];
    }
}

// The window that the person works with stays in front while an extra monitor comes or goes, and for a moment after that.
//
// Ubuntu's desktop icons are made anew after each change of the monitors. Their new windows take the keyboard, and then that extension activates whichever window was used last. While virtual-virtman
// puts all windows back to their places, that can be any of them. So the window in front fell behind another one and came back about a second later. When two VMs start, that happened four times.
//
// So this remembers which window has the keyboard, and which ones lie beneath it. When that changes without the person having done it, it is put right before GNOME draws the next picture, and nobody sees
// it. Whatever the person does counts at once: another window that they choose is the one that is kept from then on, and so is a new one that opens.
const KEEP = 5000;                              // ms after the last change of the monitors. On a busy computer the icons took two seconds
const CLICKED = 500;                            // ms after a click in which another window may come forward: a link in one program can open in another, and GNOME doesn't say that the click was the reason
const MOST_KEPT = 5;                            // how often it is put right at most, until the monitors have been quiet for KEEP. Another program may want it otherwise, and the two must not pull at a window for
                                                // ever. Nothing resets this in between. 0 turns all of this off
const LONGEST = 30000;                          // ms that this lasts at most while the monitors keep changing. A VM's helper that comes and goes every few seconds must not make it last for ever
class Front {
    // names: the computer's own monitors. What is on a VM's monitor is left alone: it comes home beneath the windows here when that monitor goes, see window_places.py.
    constructor(names) {
        this.names = names;
        this._times = 0;                        // how often it was put right. Not the length of the next one, which the Debug report empties
        this._began = GLib.get_monotonic_time();
        this.undone = [];                       // which windows came forward and were put back, for virtual-virtman's log
        this._window = null;
        this._under = null;                     // the windows beneath it, or null: not noted yet
        this._known = new Set(usual());         // a window that isn't among these is new, so it may take the keyboard
        this._clicked = 0;
        this._later = 0;
        this._ids = [[global.display, global.display.connect('notify::focus-window', () => this._focused())],
            [global.display, global.display.connect('restacked', () => this._look())]];
        // GNOME's own stage doesn't hear of a click in a program's window, but such a filter does. Since GNOME 46
        this._filter = Clutter.Event.add_filter?.(global.stage, event => {
            if ([Clutter.EventType.BUTTON_PRESS, Clutter.EventType.TOUCH_BEGIN].includes(event.type()))
                this._clicked = GLib.get_monotonic_time();
            return Clutter.EVENT_PROPAGATE;
        }) ?? 0;
        this.follow(global.display.focus_window);
        this._note();                           // at once, because everything still is where it belongs
    }

    destroy() {
        for (const [what, id] of this._ids)
            what.disconnect(id);
        if (this._filter)
            Clutter.Event.remove_filter(this._filter);
        if (this._later)
            global.compositor.get_laters().remove(this._later);
        this._later = this._filter = 0;
        this._window = null;
    }

    // This window is the one to keep from now on. null or a window of the desktop itself: none is.
    follow(w) {
        const manager = global.backend.get_monitor_manager();
        const mine = w && !w.is_override_redirect() && ![Meta.WindowType.DESKTOP, Meta.WindowType.DOCK].includes(w.get_window_type()) &&
            this.names.some(name => manager.get_monitor_for_connector(name) === w.get_monitor());
        this._window = mine ? w : null;
        this._known = new Set(usual());
        this._under = null;                     // it can still be on its way to the top, so what is beneath it is noted a moment later
        this._look();
    }

    _note() {
        const all = this._window ? this._stack() : [];
        this._under = new Set(all.slice(0, Math.max(all.indexOf(this._window), 0)));
    }

    // All windows with a place in the order, the lowest one first.
    _stack() {
        return global.display.sort_windows_by_stacking(global.get_window_actors().map(actor => actor.meta_window).filter(w => w && !w.is_override_redirect()));
    }

    // Whether the window is still one that can be in front. Minimizing and closing are always somebody's wish.
    get _good() {
        const w = this._window;
        return !!w && !!w.get_compositor_private() && !w.minimized && w.located_on_workspace(global.workspace_manager.get_active_workspace());
    }

    // Another window has the keyboard now. Was it the person?
    _focused() {
        const w = global.display.focus_window;
        if (w === this._window)
            return;
        // While GNOME works on a click or a key, it says so here: also for the dock, Alt+Tab and the overview. Extensions that act by themselves have no such event
        const person = Clutter.get_current_event() || GLib.get_monotonic_time() - this._clicked < CLICKED * 1000 || Main.overview.visible;
        const fresh = w && !this._known.has(w) && usual().includes(w), dialog = w && this._window && w.get_transient_for() === this._window;
        if (w && (person || fresh || dialog) || this._window && !this._good)
            this.follow(w);
        else
            this._look();
    }

    // Look at it once all of this is done, but before the next picture. Not at once: GNOME is in the middle of changing the order just now.
    _look() {
        if (this._later || !this._window)
            return;
        this._later = global.compositor.get_laters().add(Meta.LaterType.BEFORE_REDRAW, () => {
            this._later = 0;
            this._right();
            return GLib.SOURCE_REMOVE;
        });
    }

    _right() {
        const w = this._window;
        // A menu of GNOME's panel, its question for a password and the overview have the keyboard by right
        if (!this._good || Main.actionMode !== Shell.ActionMode.NORMAL || this._times >= MOST_KEPT || GLib.get_monotonic_time() - this._began > LONGEST * 1000)
            return;
        if (!this._under) {
            this._note();
            return;
        }
        const focus = global.display.focus_window, all = this._stack(), r = w.get_frame_rect();
        const above = all.slice(all.indexOf(w) + 1).filter(one => this._under.has(one) && !one.minimized && !one.is_above() && one.get_frame_rect().overlap(r));
        if (focus?.is_fullscreen())             // a film or a game, on whatever monitor. Taking the keyboard from it is worse than being behind it
            return;
        const lost = focus !== w && focus?.get_transient_for() !== w;
        if (!above.length && !lost)
            return;
        this._times++;
        this.undone.push((above.at(-1) ?? focus)?.get_id() ?? 0);
        if (lost)
            w.activate(Math.floor(GLib.get_monotonic_time() / 1000));        // Xwayland has the same clock, so it isn't asked: GNOME would stand still until it answers. This also raises the window. Then it is the window used last as well, so the icons' extension activates this one
        else
            w.raise();
    }
}

// Smart Auto Move NG is an extension that many people have: it remembers where each program's window was, and puts it there again when the program opens. Two things went wrong beside it.
//
// It remembers places as numbers on the whole desktop. A VM's monitor at the left moves all monitors that stand right of it, so the same numbers are another place, and a program from this computer's
// own monitor opened on the VM's one. Here the remembered places of closed programs move along with the monitors. Those of open ones it writes anew by itself. A place on a VM's monitor lies
// outside the desktop while that is away. GNOME shows a program that opens then at the nearest place that is there, and when the monitor is back, the numbers fit again.
//
// It also gave virtual-virtman's windows, the screens of VMs among them, the size of whichever one it had remembered. virtual-virtman remembers them itself, each screen on its own. So it gets an entry
// in the list of exceptions that Smart Auto Move NG has for this, where the person sees it and can take it out. It is made only once, so it stays away then.
//
// Only its settings are used, and everything here is over when they aren't as expected: then it is as without this class.
const MOVER = 'SmartAutoMoveNG@lauinger-clan.de';
const OURS = 'virtmenu';                        // the class of all of virtual-virtman's windows
const SETTLED = 1000;                           // ms after the last change of the monitors. GNOME puts a new one somewhere first, and virtual-virtman moves it to its place after that
class Beside {
    // lent(name): whether this monitor is or was a VM's. Only the others tell how far the desktop has moved
    constructor(lent) {
        this._lent = lent;
        this._file = Gio.File.new_for_path(GLib.build_filenamev([GLib.get_user_state_dir(), 'virtmenu', 'beside.json']));
        // at: {name of a monitor: [x, y]} for which the remembered places hold. It is in a file, because signing out with a VM's monitor there would leave them wrong otherwise. told: the exception was made
        this._known = {at: null, told: false};
        try {
            const [ok, text] = this._file.load_contents(null);
            if (ok)
                Object.assign(this._known, JSON.parse(new TextDecoder().decode(text)));
        } catch {                               // there is none yet
        }
        this._timer = this._changed = 0;
        this._ids = [[Main.layoutManager, Main.layoutManager.connect('monitors-changed', () => this._soon())],
            [Main.extensionManager, Main.extensionManager.connect('extension-state-changed', (_m, one) => one.uuid === MOVER && this._soon())]];
        this._soon();
    }

    destroy() {
        for (const [what, id] of this._ids)
            what.disconnect(id);
        if (this._timer)
            GLib.source_remove(this._timer);
        this._timer = 0;
    }

    _soon() {
        this._changed ||= Date.now();
        if (this._timer)
            GLib.source_remove(this._timer);
        this._timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, SETTLED, () => {
            this._timer = 0;
            try {
                this._look();
            } catch (e) {
                logError(e, 'virtual-virtman: beside Smart Auto Move NG');
            }
            this._changed = 0;
            return GLib.SOURCE_REMOVE;
        });
    }

    _look() {
        const mover = Main.extensionManager.lookup(MOVER)?.stateObj;
        if (!mover?._settings)                  // it isn't there, or it is off. What it remembers waits, and so does what we know of it
            return;
        const settings = mover.getSettings(), before = JSON.stringify(this._known);
        if (!this._known.told) {
            const all = JSON.parse(settings.get_string('overrides'));
            if (!Object.hasOwn(all, OURS))
                settings.set_string('overrides', JSON.stringify({...all, [OURS]: [{action: 0}]}));         // 0: it leaves these windows alone
            this._known.told = true;
        }
        const manager = global.backend.get_monitor_manager(), now = {};
        for (const one of manager.get_logical_monitors()) {
            const name = one.get_monitors()[0].get_connector(), m = Main.layoutManager.monitors[manager.get_monitor_for_connector(name)];
            if (m && !this._lent(name))
                now[name] = [m.x, m.y];
        }
        const was = this._known.at ?? now, both = Object.keys(now).filter(name => was[name]);
        const ways = new Set(both.map(name => `${now[name][0] - was[name][0]} ${now[name][1] - was[name][1]}`));
        if (ways.size === 1) {                  // otherwise the person has put the monitors in another order, and nobody can say where things belong now
            const [x, y] = [...ways][0].split(' ').map(Number);
            if (x || y)
                this._shift(mover, settings, x, y);
        }
        if (Object.keys(now).length)
            this._known.at = now;
        if (JSON.stringify(this._known) !== before) {
            GLib.mkdir_with_parents(this._file.get_parent().get_path(), 0o700);
            this._file.replace_contents(new TextEncoder().encode(JSON.stringify(this._known)), null, false, Gio.FileCreateFlags.NONE, null);
        }
    }

    // All places of closed programs, so many pixels further to the right and down.
    _shift(mover, settings, x, y) {
        mover._flushQueuedSaveSettings?.();     // it writes down what it knows only after a second, and would lose what it has not written when we write
        const all = JSON.parse(settings.get_string('saved-windows'));
        for (const w of Object.values(all).flat()) {
            // The place of an open one is right already, and so is that of one that was closed after the monitors had moved
            if (w.occupied || w.last_seen > this._changed || !Number.isFinite(w.x) || !Number.isFinite(w.y))
                continue;
            w.x += x;
            w.y += y;
            const on = Main.layoutManager.monitors.find(m => w.x + w.width / 2 >= m.x && w.x + w.width / 2 < m.x + m.width && w.y + w.height / 2 >= m.y && w.y + w.height / 2 < m.y + m.height);
            if (on)
                w.monitor = on.index;
        }
        settings.set_string('saved-windows', JSON.stringify(all));
    }
}

export default class Windows {
    enable() {
        this._lent = new Map();                 // {monitor: Lent}
        this._snaps = new Map();                // {window: what calls it off}, places that wait for the end of a drag, see Snap()
        this._watches = new Map();              // {name on the bus: number of the watch}, so that all of it ends with the program that asked for it
        this._bus = Gio.DBusExportedObject.wrapJSObject(FACE, this);
        this._bus.export(Gio.DBus.session, PATH);
        this._front = null;                     // {front, timer} from the first change of the monitors until KEEP after the last one, see _keepFront()
        this._still = null;                     // {still, timer, watch} while the monitors change, see Hold()
        this._ours = new Set();                 // the names of all monitors that were lent since we began, see Beside
        this._beside = new Beside(name => this._ours.has(name));
        this._asks = 0;                         // the number of our place in the row of those whom GNOME asks about its shortcuts, or 0, see _listen()
    }

    disable() {
        this.Release();
        this._beside.destroy();
        this._beside = null;
        this._endFront();
        for (const [name, lent] of this._lent)
            this._end(name, lent);              // also when the screen is locked. Whoever sits at the VM's monitor must not go on seeing the programs then
        for (const id of this._watches.values())
            Gio.bus_unwatch_name(id);
        this._listen();
        for (const off of [...this._snaps.values()])
            off();
        this._lent = this._watches = this._snaps = null;
        this._bus.unexport();
        this._bus = null;
    }

    // Keep the picture of these monitors as it is until Release(). Returns whether it worked. This form with the invocation says who asks.
    HoldAsync([names], invocation) {
        this.Release();
        this._keepFront(names, HOLD + KEEP);
        try {
            this._still = {still: new Still(names)};
            this._still.timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, HOLD, () => {
                this._still.timer = 0;
                this.Release();
                return GLib.SOURCE_REMOVE;
            });
            this._still.watch = Gio.bus_watch_name(Gio.BusType.SESSION, invocation.get_sender(), Gio.BusNameWatcherFlags.NONE, null, () => this.Release());
        } catch (e) {
            logError(e, 'virtual-virtman: the still picture');       // without it there is only the flash
        }
        invocation.return_value(new GLib.Variant('(b)', [!!this._still]));
    }

    Release() {
        const was = this._still;
        this._still = null;
        if (!was)
            return;
        if (was.timer)
            GLib.source_remove(was.timer);
        if (was.watch)
            Gio.bus_unwatch_name(was.watch);
        was.still.destroy();
        if (this._front)
            this._keepFront(this._front.front.names, KEEP);
    }

    // Keep the window in front there for so many ms from now on. The next change of the monitors often comes soon, and then the same window still counts.
    _keepFront(names, time) {
        if (!MOST_KEPT)                         // off: not even the filter for clicks is there then
            return;
        try {
            this._front ??= {front: new Front(names), timer: 0};
            this._front.front.names = names;
            if (this._front.timer)
                GLib.source_remove(this._front.timer);
            this._front.timer = GLib.timeout_add(GLib.PRIORITY_DEFAULT, time, () => {
                this._front.timer = 0;
                this._endFront();
                return GLib.SOURCE_REMOVE;
            });
        } catch (e) {
            logError(e, 'virtual-virtman: the window in front');        // virtual-virtman still brings its own window back a second later
        }
    }

    _endFront() {
        const was = this._front;
        this._front = null;
        if (was?.timer)
            GLib.source_remove(was.timer);
        was?.front.destroy();
    }

    // For the Debug report: the numbers of the windows that came forward by themselves since the monitors began to change, and were put back at once.
    Kept() {
        const undone = this._front?.front.undone ?? [];
        return JSON.stringify(undone.splice(0));
    }

    // All windows, the lowest one first, so that a drawing in this order looks like the screen.
    List() {
        const tracker = Shell.WindowTracker.get_default();
        const now = global.workspace_manager.get_active_workspace();
        return JSON.stringify(global.display.sort_windows_by_stacking(usual()).map(w => {
            const r = w.get_frame_rect(), app = tracker.get_window_app(w), known = app && !app.is_window_backed();
            // key and icon: what GNOME's own dock and panel go by. Two programs can have the same name, such as a terminal and one for root. A program without a .desktop file has neither, and then its
            // "app" would be another one for each window
            return {id: w.get_id(), app: app?.get_name() ?? w.get_wm_class() ?? '', key: known ? app.get_id() : '', icon: known ? app.get_icon()?.to_string() ?? '' : '', title: w.get_title() ?? '', pid: w.get_pid(),
                at: [r.x, r.y, r.width, r.height], hidden: w.minimized || !w.located_on_workspace(now), large: maximized(w) || w.is_fullscreen()};
        }));
    }

    // Put one window at this place. A maximized one fills its new monitor as it did the old one. Returns false when the window has been closed.
    Place(id, x, y, width, height) {
        const w = usual().find(one => one.get_id() === id);
        if (!w)
            return false;
        const large = maximized(w), full = w.is_fullscreen();
        // A window that fills a monitor can't be moved, so it is let go first and filled again afterwards
        if (full)
            w.unmake_fullscreen();
        if (large)
            setMaximized(w, false);
        if (w.minimized)
            w.unminimize();
        const now = global.workspace_manager.get_active_workspace();
        if (!w.located_on_workspace(now))
            w.change_workspace(now);
        w.move_resize_frame(true, x, y, width, height);
        if (large)
            setMaximized(w, true);
        if (full)
            w.make_fullscreen();
        w.raise();
        return true;
    }

    // Put one window exactly where the VM's own system has snapped it, for example with the snap layouts of Windows 11. Unlike Place(), it never fills the monitor again: a window that is let go
    // at the upper edge can have been maximized or tiled by GNOME a moment before, and that is just what the person did not choose. While it is still being dragged, GNOME would go on moving
    // it with the mouse, so then it waits for the end of that. Returns false when the window has been closed.
    Snap(id, x, y, width, height) {
        const w = usual().find(one => one.get_id() === id);
        if (!w)
            return false;
        this._snaps.get(id)?.();                // only the newest place counts
        const put = () => {
            if (w.is_fullscreen())
                w.unmake_fullscreen();
            setMaximized(w, false);             // also when it fills only one half, which GNOME counts as maximized in its height alone
            if (w.minimized)
                w.unminimize();
            w.move_resize_frame(true, x, y, width, height);
        };
        if (!global.display.is_grabbed?.()) {
            put();
            return true;
        }
        const ids = [];
        const over = () => {
            for (const [what, one] of ids)
                what.disconnect(one);
            this._snaps.delete(id);
        };
        // GNOME tells the end of a drag first and maximizes or tiles afterwards, so this waits until it has nothing else to do
        ids.push([global.display, global.display.connect('grab-op-end', () => {
            over();
            const later = GLib.idle_add(GLib.PRIORITY_DEFAULT_IDLE, () => {
                this._snaps?.delete(id);
                put();
                return GLib.SOURCE_REMOVE;
            });
            this._snaps.set(id, () => {
                GLib.source_remove(later);
                this._snaps.delete(id);
            });
        })], [w, w.connect('unmanaged', () => {
            this._snaps?.get(id)?.();
        })]);
        this._snaps.set(id, over);
        return true;
    }

    // Where the mouse pointer is.
    Pointer() {
        return global.get_pointer().slice(0, 2);
    }

    // Put the mouse pointer there. When the desktop grows to the left, all monitors get other numbers, and the pointer would seem to jump, see virtmenu/desk_more.py.
    // GNOME 48 moved the way to the mouse, so both are tried.
    Point(x, y) {
        const backend = global.stage.get_context?.().get_backend?.() ?? Clutter.get_default_backend();
        backend.get_default_seat().warp_pointer(x, y);
    }

    emit(to, signal, kind, values) {
        this._bus?.get_connection()?.emit_signal(to, PATH, 'org.virtmenu.Windows', signal, new GLib.Variant(kind, values));
    }

    _end(name, lent) {
        lent.destroy();
        this._lent.delete(name);
        this._listen();
        this.emit(lent._to, 'Parts', '(ss)', [name, JSON.stringify({over: true})]);
    }

    // virtual-virtman shows this monitor on a VM's one from now on. around: whether the VM's own desktop stays visible around the programs. This form with the invocation says who asks.
    LendAsync([name, around], invocation) {
        const who = invocation.get_sender();
        this._lent.get(name)?.destroy();
        this._lent.delete(name);
        this._listen();
        const found = global.backend.get_monitor_manager().get_monitor_for_connector(name) >= 0;
        if (found) {
            this._ours.add(name);
            this._lent.set(name, new Lent(this, who, name, around));
            if (!this._watches.has(who)) {
                this._watches.set(who, Gio.bus_watch_name(Gio.BusType.SESSION, who, Gio.BusNameWatcherFlags.NONE, null, () => {
                    for (const [one, lent] of this._lent ?? []) {
                        if (lent._to === who) {
                            lent.destroy();
                            this._lent.delete(one);
                        }
                    }
                    if (this._lent)
                        this._listen();
                    if (this._watches?.has(who)) {
                        Gio.bus_unwatch_name(this._watches.get(who));
                        this._watches.delete(who);
                    }
                }));
            }
        }
        invocation.return_value(new GLib.Variant('(b)', [found]));
    }

    // Whether new windows shall open on the computer's own monitors when the mouse is on this one. It lasts as long as the monitor is lent.
    Away(name, away) {
        const lent = this._lent.get(name);
        if (lent)
            lent.away = away;
        return !!lent;
    }

    Act(name, id, what, place) {
        // Somebody chose it, in the VM or in virtual-virtman
        const w = ['front', 'back'].includes(what) && usual().find(one => one.get_id() === id);
        if (w)
            this._front?.front.follow(w);
        this._lent.get(name)?.act(id, what, place);
    }

    // Whether the desktop's shortcuts go to the VM while the mouse is on this monitor, see Lent.takes(). It lasts as long as the monitor is lent.
    Keys(name, there) {
        const lent = this._lent.get(name);
        if (lent)
            lent.keysThere = there;
        this._listen();
        return !!lent;
    }

    // GNOME asks us about its shortcuts only while a monitor wants them. It asks only about those that it has. Ctrl+Alt+Backspace
    // is none, and Ctrl+Alt+Delete is only one where the desktop has it for signing out. So both are made some for as long. Where GNOME has it already, it doesn't give it twice, and that is fine.
    _listen() {
        const want = [...this._lent.values()].some(lent => lent.keysThere);
        if (want === !!this._asks)
            return;
        if (want) {
            this._extra = ['<Control><Alt>BackSpace', '<Control><Alt>Delete'].map(keys => global.display.grab_accelerator(keys, Meta.KeyBindingFlags.NONE))
                .filter(number => number > 0).map(number => [number, Meta.external_binding_name_for_action(number)]);
            for (const [, name] of this._extra)
                Main.wm.allowKeybinding(name, Shell.ActionMode.NORMAL);                 // or GNOME says no before it asks us
            // For our own ones the answer is always yes: with the mouse elsewhere, the program that has the keyboard gets it as if we weren't there
            this._asks = global.window_manager.connect('filter-keybinding', (_wm, binding) =>
                [...this._lent.values()].some(lent => lent.takes(binding)) || this._extra.some(([, name]) => name === binding.get_name()));
        } else {
            global.window_manager.disconnect(this._asks);
            this._asks = 0;
            for (const [number, name] of this._extra) {
                global.display.ungrab_accelerator(number);
                Main.wm.allowKeybinding(name, Shell.ActionMode.NONE);
            }
        }
    }

    Covers(name, behind, places) {
        this._lent.get(name)?.covers(behind, places);
    }

    // The number of the computer's own monitor for new windows: the main one, or else the first that isn't lent. -1: there is none.
    home() {
        const manager = global.backend.get_monitor_manager(), lent = [...this._lent.keys()].map(name => manager.get_monitor_for_connector(name));
        return [Main.layoutManager.primaryIndex, ...Main.layoutManager.monitors.map(m => m.index)].find(n => n >= 0 && !lent.includes(n)) ?? -1;
    }

    // Whether the pointer can be told apart from the picture. Without this function, GNOME has to draw it into the picture.
    Pointers() {
        return !!Shell.Screenshot.composite_to_stream;
    }

    Return(name) {
        const lent = this._lent.get(name);
        if (lent)
            this._end(name, lent);
    }
}
