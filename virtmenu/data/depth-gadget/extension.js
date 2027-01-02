// SPDX-License-Identifier: GPL-2.0-or-later
// AmigaGadget: the Amiga's front/back button for GNOME.
//
// Each click sends the window in front to the back of its monitor's pile, and the next one is in front and has the keyboard. Nothing else about the order changes, so clicking on and on
// at the same spot goes through all windows in a steady order and then starts over.
//
// Its first name was Depth Gadget. The inner names keep that, so that an update finds the settings and there are never two of it.
//
// On Wayland only the desktop itself can change the order of other programs' windows, so this has to be an extension of GNOME and can't be a program by itself.
//
// Where the buttons are:
//   corner  At the right end of GNOME's top bar. A monitor without a top bar gets a floating one. It stays left of the place where full-size windows have their close button.
//   bar     In the window list: in every panel of Dash to Panel, or of GNOME's own extension "Window List".
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Meta from 'gi://Meta';
import St from 'gi://St';
import * as BoxPointer from 'resource:///org/gnome/shell/ui/boxpointer.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';

const WIDTH = 52, HEIGHT = 34;                  // the floating button at 100 %, before the desktop's own enlargement
const SHAPE = WIDTH / HEIGHT;                   // in a bar the height is given, and the width follows
const WINDOW_LIST = 'window-list@gnome-shell-extensions.gcampax.github.com';
const PATH = '/org/gnome/Shell/Extensions/DepthGadget';
const FACE = '<node><interface name="org.gnome.Shell.Extensions.DepthGadget"><method name="Report"><arg type="s" direction="out" name="text"/></method><method name="Sizes"><arg type="s" direction="out" name="text"/></method></interface></node>';
const GAP = 12;                                 // between this button and the one of a VM, on a VM's monitor
const COVER = 'virtual-virtman cover';          // the name of virtual-virtman's invisible layers, see _watchCovers()
const LOG = 60;                                 // how many lines the report keeps

// --- the windows -----------------------------------------------------------------------------------------------------------------------------------------------------------------------

// The windows that a person would call one, on the workspace that is shown. Not the icons of the desktop, docks, menus and tooltips. Minimized ones stay minimized: that was somebody's wish.
// Windows that are always on top can't go to the back, so they don't take part either.
function usable(w) {
    return w && !w.minimized && !w.is_override_redirect() && !w.is_skip_taskbar() && !w.is_above() && !!w.get_compositor_private() &&
        w.located_on_workspace(global.workspace_manager.get_active_workspace()) &&
        [Meta.WindowType.NORMAL, Meta.WindowType.DIALOG, Meta.WindowType.MODAL_DIALOG, Meta.WindowType.UTILITY].includes(w.get_window_type());
}

// A dialog and the window that it belongs to go together, because GNOME never lets a dialog be behind its window.
function root(w) {
    for (let parent = w.get_transient_for(); parent; parent = w.get_transient_for())
        w = parent;
    return w;
}

// The piles of one monitor: each is a window with its dialogs, the lowest of them first. The pile in front comes first.
function piles(monitor) {
    const all = global.display.sort_windows_by_stacking(global.get_window_actors().map(actor => actor.meta_window).filter(usable));
    const found = new Map();
    for (const w of all.reverse()) {
        const key = root(w);
        if (!found.has(key))
            found.set(key, []);
        found.get(key).unshift(w);
    }
    return [...found].filter(([key, members]) => (usable(key) ? key : members[0]).get_monitor() === monitor).map(([, members]) => members);
}

// For the report: the program and a number. No titles, because they can hold private things, such as the name of a web page.
function name(w) {
    return w ? `${w.get_wm_class() ?? '?'}#${w.get_id()}` : 'none';
}

function isMaximized(w) {                       // GNOME 49 gave this another name
    return w.is_maximized ? w.is_maximized() : w.get_maximized() === Meta.MaximizeFlags.BOTH;
}

// --- the button ----------------------------------------------------------------------------------------------------------------------------------------------------------------------

// Draws the gadget of Workbench 2: two sheets, one over the other, on a raised plate. Pressed, the plate is sunken and the sheets change places.
function draw(area, pressed) {
    const cr = area.get_context(), [w, h] = area.get_surface_size(), line = Math.max(1, Math.round(h / 17));
    const box = (x, y, width, height, r, g, b) => {
        cr.setSourceRGB(r, g, b);
        cr.rectangle(Math.round(x), Math.round(y), Math.round(width), Math.round(height));
        cr.fill();
    };
    const light = pressed ? [0, 0, 0] : [1, 1, 1], dark = pressed ? [1, 1, 1] : [0, 0, 0];
    // A black line around everything, and a light one within it. With both, the button stands out from any wallpaper, light or dark
    box(0, 0, w, h, 0, 0, 0);
    box(line, line, w - 2 * line, h - 2 * line, ...dark);
    box(line, line, w - 3 * line, h - 3 * line, ...light);
    box(2 * line, 2 * line, w - 4 * line, h - 4 * line, 0.4, 0.533, 0.733);     // the blue of the Workbench
    const sheet = (x, y, ...colour) => {
        box(w * x, h * y, w * 0.46, h * 0.42, 0, 0, 0);
        box(w * x + line, h * y + line, Math.round(w * 0.46) - 2 * line, Math.round(h * 0.42) - 2 * line, ...colour);
    };
    sheet(0.16, 0.18, ...pressed ? [1, 1, 1] : [0.67, 0.67, 0.67]);
    sheet(0.38, 0.40, ...pressed ? [0.67, 0.67, 0.67] : [1, 1, 1]);
    cr.$dispose();
}

// where: the word for the report. monitor: a function, because monitors get other numbers when one comes or goes.
function makeButton(owner, where, monitor) {
    const area = new St.DrawingArea({x_expand: true, y_expand: true});
    const button = new St.Button({
        child: area, reactive: true, track_hover: true, can_focus: false, x_expand: false, y_expand: true, name: 'depth-gadget',
        button_mask: St.ButtonMask.ONE | St.ButtonMask.THREE, accessible_name: 'Front and back: show the next window', style: 'padding: 0; margin: 0; border: 0;',
    });
    area.connect('repaint', () => draw(area, button.pressed));
    button.connect('notify::pressed', () => area.queue_repaint());
    button.connect('clicked', (_button, which) => {
        if (which === 3)
            owner.openPreferences();
        else
            owner.next(monitor(), where);
    });
    return button;
}

// virtual-virtman shows programs of this computer on a VM's monitor. There it sends only the parts of the picture that it knows: windows, and GNOME's own menus, which are BoxPointers directly
// in GNOME's uiGroup. So on such a monitor the button is put into an otherwise empty BoxPointer. Then it is seen in the VM and can be clicked there, and virtual-virtman needs no change.
function makeHolder(virtual) {
    if (!virtual)
        return new St.Bin({visible: false});
    const holder = new BoxPointer.BoxPointer(St.Side.TOP);
    holder.visible = false;
    return holder;
}

// --- the extension -------------------------------------------------------------------------------------------------------------------------------------------------------------------

export default class DepthGadget extends Extension {
    enable() {
        this._settings = this.getSettings();
        this._log = [];
        this._ids = [];
        this._floating = [];                    // {holder, button, monitor}
        this._inBars = [];                      // {button, what, monitor}
        this._later = 0;
        this._timers = new Set();
        this._aside = new Map();                // for a VM's monitor: how far from the right edge the button is, if it had to give way
        const on = (what, signal, then) => this._ids.push([what, what.connect(signal, then)]);
        // Apply changes one setting after the other. The top bar and all windows below it may move with each, so all of them together count, a moment later
        on(this._settings, 'changed', () => {
            this._changed ||= this._after(60, () => {
                this._changed = 0;
                this._rebuild();
            });
        });
        // Monitors come and go, also those that virtual-virtman adds, and then GNOME and Dash to Panel make their bars anew.
        // At once, because a full-screen program such as Kodi can change the monitor's mode when it starts, and the button shall not come late then. And again once the other bars are there.
        on(Main.layoutManager, 'monitors-changed', () => {
            this._rebuild();
            this._rebuildSoon();
        });
        on(Main.extensionManager, 'extension-state-changed', (_manager, other) => {
            if (other.uuid !== this.uuid)
                this._rebuildSoon();
        });
        on(St.ThemeContext.get_for_stage(global.stage), 'notify::scale-factor', () => this._rebuildSoon());
        for (const signal of ['restacked', 'in-fullscreen-changed', 'window-entered-monitor', 'window-left-monitor'])
            on(global.display, signal, () => this._showSoon());
        // On a VM's monitor the button goes with the last window. That is known only when GNOME has taken the closed one away, and nothing above tells when one is minimized
        on(global.window_group, 'child-removed', () => this._showSoon());
        for (const signal of ['minimize', 'unminimize'])
            on(global.window_manager, signal, () => this._showSoon());
        for (const signal of ['showing', 'hidden'])
            on(Main.overview, signal, () => this._showSoon());
        on(global.stage, 'before-paint', () => this._follow());
        for (const property of ['visible', 'y', 'translation-y'])
            on(Main.layoutManager.panelBox, `notify::${property}`, () => this._showSoon());
        on(global.workspace_manager, 'active-workspace-changed', () => this._showSoon());
        this._watchCovers();
        this._bus = Gio.DBusExportedObject.wrapJSObject(FACE, this);
        this._bus.export(Gio.DBus.session, PATH);
        this._rebuild();
        this._rebuildSoon();                    // the other extensions may still be on their way
    }

    disable() {
        for (const [what, id] of this._ids)
            what.disconnect(id);
        this._unwatchCovers();
        for (const id of this._timers)
            GLib.source_remove(id);
        this._timers.clear();
        if (this._later)
            global.compositor.get_laters().remove(this._later);
        this._later = 0;
        this._changed = this._soon = 0;
        this._clear();
        this._growBar(0);
        this._bus.unexport();
        this._bus = this._settings = null;
        this._ids = [];
    }

    _after(ms, then) {
        const id = GLib.timeout_add(GLib.PRIORITY_DEFAULT, ms, () => {
            this._timers.delete(id);
            then();
            return GLib.SOURCE_REMOVE;
        });
        this._timers.add(id);
        return id;
    }

    _note(text) {
        this._log.push(`${GLib.DateTime.new_now_local().format('%H:%M:%S.%f').slice(0, 12)} ${text}`);
        this._log.splice(0, this._log.length - LOG);
    }

    // --- what a click does ---

    // The window in front goes to the back, and the one that was behind it is in front and has the keyboard.
    next(monitor, where) {
        const all = piles(monitor), time = global.get_current_time();
        if (all.length < 2) {
            this._note(`${where}, monitor ${monitor + 1}: ${all.length ? 'only one window' : 'no window'}`);
            all[0]?.at(-1).activate(time);
            return;
        }
        const [front, then] = all;
        // The top one first and the window itself last. So the window is the lowest of all, and its dialogs are right above it.
        for (const w of [...front].reverse())
            w.lower();
        then.at(-1).activate(time);
        this._note(`${where}, monitor ${monitor + 1}, ${all.length} windows: ${name(front.at(-1))} to the back, ${name(then.at(-1))} in front`);
        // Another program may put its window in front again. If that happens, the report shall say so.
        const number = this._clicks = (this._clicks ?? 0) + 1;
        this._after(1000, () => {
            const now = piles(monitor)[0]?.at(-1);
            if (number === this._clicks && now !== then.at(-1))
                this._note(`  1 s later ${name(now)} is in front instead`);
            else if (number === this._clicks && global.display.focus_window !== now)
                this._note(`  1 s later the keyboard is with ${name(global.display.focus_window)}`);
        });
    }

    // --- where the buttons are ---

    _clear() {
        // The lists are emptied first: a button that goes away tells that the mouse has left it, and _show() must not touch what is half gone
        const bars = this._inBars, floating = this._floating;
        this._inBars = [];
        this._floating = [];
        for (const {button, holder, above} of bars) {
            if (!button._gone)                  // otherwise its bar was taken down, and the holder with it
                holder.destroy();
            if (above) {
                Main.layoutManager.removeChrome(above);
                above.destroy();
            }
        }
        for (const {holder} of floating) {
            Main.layoutManager.removeChrome(holder);
            holder.destroy();
        }
    }

    // Several things change at once when a monitor comes, and the bars need a moment to be made.
    _rebuildSoon() {
        if (this._soon)
            return;
        this._soon = this._after(700, () => {
            this._soon = 0;
            this._rebuild();
        });
    }

    // height: of the bar at 100 %. how: what happens when the person wants a larger button than that.
    //   'up'    the button rises over the upper edge of a bar at the bottom. It covers a little of a window there, and nothing that people click often. Dash to Panel cuts off what is beyond its
    //           bar, so the button itself lies above the bar then, and only an empty place for it is in there. _follow() keeps the two together.
    //   'grown' the bar has become higher with it, see _growBar().
    //   'fits'  the bar is at the top and keeps its height. Below it are the buttons that close a window, so the button only gets wider.
    _addToBar(box, height, what, monitor, how) {
        const size = this._settings.get_int('size') / 100, within = (n, most) => Math.max(1, Math.min(Math.round(n), most));
        // Any size is possible, but none beyond the monitor
        const high = within(how === 'up' || size < 1 ? height * size : how === 'grown' ? Main.panel.height : height, monitor.height), wide = within(height * SHAPE * size, monitor.width);
        const button = makeButton(this, what, () => monitor.index);
        // The bar lays out the holder, which has the bar's height. Within it the button has its own size and may be higher
        const room = how === 'grown' ? high : height;
        const holder = new St.Widget({layout_manager: new Clutter.FixedLayout(), width: wide, height: room, x_expand: false, y_expand: false, y_align: Clutter.ActorAlign.CENTER});
        button.set_size(wide, high);
        let above = null;
        if (high > room) {
            above = new St.Bin({child: button, visible: false});
            Main.layoutManager.addTopChrome(above);
        } else {
            button.set_position(0, how === 'up' ? room - high : 0);
            holder.add_child(button);
        }
        holder.connect('destroy', () => {
            button._gone = true;
            above?.hide();
        });
        if (what === 'corner')
            this._place(box, holder);
        else
            box.add_child(holder);              // the last place, at the right end
        this._inBars.push({button, holder, above, what, monitor, wide, high});
    }

    // Before each picture: a button above a bar goes where its place in the bar is. Nothing tells when a bar slides away or other things in it get wider. It costs almost nothing, and without such
    // a button nothing at all.
    _follow() {
        for (const {button, holder, above, monitor, high} of this._inBars) {
            if (!above || button._gone)
                continue;
            const [x, y] = holder.get_transformed_position(), bottom = y + holder.height;
            const there = holder.mapped && !monitor.inFullscreen && y + holder.height / 2 < monitor.y + monitor.height;
            if (there && (above.x !== Math.round(x) || above.y !== Math.round(bottom - high)))
                above.set_position(Math.round(x), Math.round(bottom - high));
            if (above.visible !== there)
                above.visible = there;
        }
    }

    // The button as far from the right end of a top bar as the person wants. What fits into that distance, such as the system menu, comes to the right of the button, and the rest of the distance
    // stays free. So the button never lies on anything, and it is at 0 in the very corner.
    _place(box, holder) {
        const distance = this._settings.get_int('bar-distance') * St.ThemeContext.get_for_stage(global.stage).scale_factor, others = box.get_children();
        let behind = 0, index = others.length;
        while (index > 0) {
            const width = others[index - 1].visible ? others[index - 1].get_preferred_width(-1)[1] : 0;
            if (behind + width > distance)
                break;
            behind += width;
            index--;
        }
        if (!distance)
            index = others.length;
        holder.set_style(`margin-right: ${Math.round((distance - behind) / St.ThemeContext.get_for_stage(global.stage).scale_factor)}px;`);
        box.insert_child_at_index(holder, index);
    }

    // GNOME's top bar gets higher with the button, if the person wants that, and returns to its own height with 0. Windows begin below it, so nothing of them is covered. Returns
    // its own height.
    _growBar(size) {
        if (this._grown)
            Main.panel.set_height(-1);          // the theme decides again
        this._grown = false;
        const own = Main.panel.get_preferred_height(-1)[1];
        if (!(own > 0))
            return Main.panel.height;
        if (size > 1) {
            this._grown = true;
            // At most a quarter of the monitor, or hardly any room would be left for windows
            Main.panel.set_height(Math.round(Math.max(own, Math.min(own * size, Main.layoutManager.primaryMonitor.height / 4))));
        }
        return own;
    }

    _rebuild() {
        this._clear();
        const corner = this._settings.get_boolean('corner'), bar = this._settings.get_boolean('bar');
        const monitors = Main.layoutManager.monitors, primary = Main.layoutManager.primaryMonitor;
        const size = this._settings.get_int('size') / 100;
        const topped = new Set();               // monitors with a button in a bar at the top, which need no floating one
        // Each part by itself: if a later version of another extension is made differently, the rest still works, and the report says what happened.
        const attempt = (what, then) => {
            try {
                then();
            } catch (e) {
                this._note(`${what}: ${e}`);
            }
        };
        let taken = false;                      // whether Dash to Panel uses GNOME's own bar
        attempt('Dash to Panel', () => {
            for (const one of global.dashToPanel?.panels ?? []) {
                taken ||= one.panel === Main.panel;
                const top = one.geom?.position === St.Side.TOP, upright = [St.Side.LEFT, St.Side.RIGHT].includes(one.geom?.position);
                if (upright || !(top ? corner : bar))
                    continue;
                this._addToBar(one._rightBox, one.geom?.innerSize || one.height, top ? 'corner' : 'window list', one.monitor, top ? 'fits' : 'up');
                if (top)
                    topped.add(one.monitor.index);
            }
        });
        attempt("GNOME's Window List", () => {
            const lists = Main.extensionManager.lookup(WINDOW_LIST)?.stateObj?._windowLists;
            for (const list of bar && lists || [])
                this._addToBar(list.get_first_child(), list.height, 'window list', list._monitor, 'up');
        });
        attempt('the top bar', () => {
            if (!corner || taken || !primary || !Main.panel.visible || !Main.layoutManager.panelBox.visible && !primary.inFullscreen) {
                this._growBar(0);
                return;
            }
            const grows = this._settings.get_boolean('grow') && size > 1, own = this._growBar(grows ? size : 0);
            this._addToBar(Main.panel._rightBox, own, 'corner', primary, grows ? 'grown' : 'fits');
            topped.add(primary.index);
        });
        attempt('the corner', () => {
            if (corner)
                monitors.forEach(monitor => this._float(monitor, topped.has(monitor.index)));
        });
        this._show();
    }

    // The name of the monitor's connector, such as DP-1. virtual-virtman's extra monitors are called Meta-1 and so on.
    _connector(monitor) {
        const manager = global.backend.get_monitor_manager();
        return manager.get_logical_monitors?.()[monitor.index]?.get_monitors()[0]?.get_connector() ??
            [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12].map(n => `Meta-${n}`).find(one => manager.get_monitor_for_connector(one) === monitor.index) ?? '?';
    }

    // topBar: the monitor has a button in its top bar. A full-screen program hides that bar, so this one takes over then, at the same place.
    _float(monitor, topBar) {
        const scale = St.ThemeContext.get_for_stage(global.stage).scale_factor, size = this._settings.get_int('size') / 100;
        const inBar = topBar && this._inBars.find(one => one.what === 'corner' && one.monitor.index === monitor.index);      // the same size as that one
        const high = inBar?.high ?? Math.max(1, Math.min(Math.round(HEIGHT * size * scale), monitor.height)), wide = inBar?.wide ?? Math.max(1, Math.min(Math.round(WIDTH * size * scale), monitor.width));
        // Beside the buttons of a full-size window. Where a top bar can come back, the place is chosen in _show()
        const connector = this._connector(monitor), virtual = connector.startsWith('Meta-'), holder = makeHolder(virtual);
        const button = makeButton(this, 'corner', () => monitor.index);
        button.set_size(wide, high);
        (holder.bin ?? holder).set_child(button);
        Main.layoutManager.addTopChrome(holder);
        // A VM's monitor can have a button of the VM's own at the usual place. This one goes to the left of it, because one on top of the other would take the mouse away from it.
        // If the VM's button turned out to be wider or elsewhere, _aside knows the better place already, see _giveWay()
        const usual = this._settings.get_int('distance') * scale + (virtual ? wide + GAP * scale : 0);
        const beside = Math.min(virtual && this._aside.get(connector) || usual, monitor.width - wide);
        // Over a film or a game it is invisible until the mouse comes to its place
        button.connect('notify::hover', () => this._show());
        this._floating.push({holder, button, monitor, topBar, connector, virtual, wide, high, beside});
    }

    _showSoon() {
        this._later ||= global.compositor.get_laters().add(Meta.LaterType.BEFORE_REDRAW, () => {
            this._later = 0;
            this._show();
            return GLib.SOURCE_REMOVE;
        });
    }

    _show() {
        // The top bar can also be taken away by an extension or hide by itself. The button never needs it: then the floating one is there.
        const box = Main.layoutManager.panelBox, bar = Main.panel.visible && box.visible && box.y + box.translation_y + box.height > (Main.layoutManager.primaryMonitor?.y ?? 0) + 1;
        for (const one of this._floating) {
            const {holder, button, monitor, topBar, virtual, wide} = one, full = monitor.inFullscreen;
            if (virtual)
                this._giveWay(one);
            const inBar = Math.min(this._settings.get_int('bar-distance') * St.ThemeContext.get_for_stage(global.stage).scale_factor, monitor.width - wide);
            const beside = one.beside;          // _giveWay() may have changed it
            // On a VM's monitor without a window of this computer there is nothing to do for the button, and the mouse there belongs to the VM alone
            const needed = !virtual || piles(monitor.index).length > 0;
            holder.visible = needed && !Main.overview.visible && (full ? this._settings.get_boolean('fullscreen') : !(topBar && bar));
            holder.set_position(monitor.x + monitor.width - wide - (topBar && full ? inBar : beside), monitor.y);
            holder.opacity = full && !button.hover ? 0 : 255;
        }
    }

    // --- together with a VM's own windows ---
    //
    // While virtual-virtman shows programs of this computer on a VM's monitor, the VM can have windows of its own in front of them, and its own AmigaGadget is always in front. The VM draws those
    // over everything of ours, but GNOME doesn't know them. So virtual-virtman puts an invisible layer over each of those places, among GNOME's windows, which sends the mouse to the VM. Our
    // button is above all windows, so also above those layers: it took the mouse although the VM's button was what people saw there, and the mouse stopped at its edge.

    // Follows those layers as they come, go and move.
    _watchCovers() {
        const watch = actor => {
            if (actor.name === COVER)
                actor.connectObject('notify::visible', () => this._showSoon(), 'notify::position', () => this._showSoon(), 'notify::size', () => this._showSoon(), this);
        };
        global.window_group.get_children().forEach(watch);
        global.window_group.connectObject('child-added', (_group, actor) => watch(actor), this);
    }

    _unwatchCovers() {
        global.window_group.disconnectObject(this);
        global.window_group.get_children().forEach(actor => actor.name === COVER && actor.disconnectObject(this));
    }

    // Goes aside for a small window of the VM, such as its own button. Where something of the VM still lies over the button, the mouse goes through to it.
    _giveWay(one) {
        const {button, monitor, connector, wide, high} = one, gap = GAP * St.ThemeContext.get_for_stage(global.stage).scale_factor;
        const covers = global.window_group.get_children().filter(actor => actor.name === COVER && actor.visible);
        const over = () => {
            const x = monitor.x + monitor.width - wide - one.beside;
            return covers.find(c => c.x < x + wide && c.x + c.width > x && c.y < monitor.y + high && c.y + c.height > monitor.y);
        };
        // Once is enough for the VM's button. A second step is for a layer that is in two pieces. Never beyond the middle, or a row of small windows could push the button across the monitor
        for (let i = 0; i < 2; i++) {
            const cover = over(), beside = cover && monitor.x + monitor.width - cover.x + gap;
            if (!cover || cover.width > 4 * wide || cover.height > 3 * high || beside > monitor.width / 2)
                break;
            one.beside = beside;
            this._aside.set(connector, beside); // it stays there, also when the monitors change. Going back would only bring both together again
        }
        button.reactive = !over();
    }

    // --- for the settings window ---

    // What a change of the settings has led to, in words for a person: how large each button is that can be seen now
    Sizes() {
        const all = [...this._inBars.filter(one => !one.button._gone && one.button.mapped), ...this._floating.filter(one => one.holder.visible).map(one => ({...one, what: one.topBar ? 'corner' : 'screen without a top bar'}))];
        return [...new Set(all.map(one => `${one.what} ${one.wide} × ${one.high}`))].join(', ');
    }


    Report() {
        const lines = [`AmigaGadget ${this.metadata['version-name']}, GNOME ${Main.sessionMode.currentMode}, ${GLib.get_os_info('PRETTY_NAME')}`];
        const have = (this._settings.settings_schema.list_keys()).map(key => `${key}=${this._settings.get_value(key).print(false)}`);
        lines.push(`Settings: ${have.join(', ')}`);
        const others = Main.extensionManager.getUuids().filter(id => Main.extensionManager.lookup(id)?.stateObj && id !== this.uuid);
        lines.push(`Other extensions: ${others.join(', ')}`, '');
        const place = actor => `${actor.get_transformed_position().map(Math.round)} size ${actor.get_transformed_size().map(Math.round)}`;
        for (const monitor of Main.layoutManager.monitors) {
            lines.push(`Monitor ${monitor.index + 1}: ${monitor.width}x${monitor.height} at ${monitor.x},${monitor.y}${monitor === Main.layoutManager.primaryMonitor ? ', the main one' : ''}${monitor.inFullscreen ? ', a full-screen program' : ''}`);
            for (const {button, what} of this._inBars.filter(one => one.monitor.index === monitor.index))
                lines.push(`  button, ${what}: ${button._gone ? 'gone with its bar' : `${button.mapped ? 'seen' : 'NOT seen'}, at ${place(button)}`}`);
            for (const {holder, button, connector} of this._floating.filter(one => one.monitor.index === monitor.index))
                lines.push(`  button, floating on ${connector}: ${holder.visible ? holder.opacity ? 'seen' : 'waits for the mouse' : 'not needed now'}${button.reactive ? '' : ', beneath a window of the VM, which gets the mouse'}${holder.visible ? `, at ${place(button)}` : ''}`);
            for (const members of piles(monitor.index)) {
                const w = members.at(-1), r = w.get_frame_rect();
                lines.push(`  ${name(w)}${members.length > 1 ? ` and ${members.length - 1} more of it` : ''}: ${r.width}x${r.height} at ${r.x},${r.y}${w.is_fullscreen() ? ', full screen' : isMaximized(w) ? ', maximized' : ''}${w.has_focus() ? ', has the keyboard' : ''}`);
            }
        }
        return [...lines, '', 'What happened:', ...this._log].join('\n');
    }
}
