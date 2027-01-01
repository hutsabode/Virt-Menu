// Depth Gadget: the Amiga's front/back button for GNOME.
//
// Each click sends the window in front to the back of its monitor's pile, and the next one is in front and has the keyboard. Nothing else about the order changes, so clicking on and on
// at the same spot goes through all windows in a steady order and then starts over.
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
const FACE = '<node><interface name="org.gnome.Shell.Extensions.DepthGadget"><method name="Report"><arg type="s" direction="out" name="text"/></method></interface></node>';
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
        const on = (what, signal, then) => this._ids.push([what, what.connect(signal, then)]);
        on(this._settings, 'changed', () => this._rebuild());
        // Monitors come and go, also those that virtual-virtman adds, and then GNOME and Dash to Panel make their bars anew.
        on(Main.layoutManager, 'monitors-changed', () => this._rebuildSoon());
        on(Main.extensionManager, 'extension-state-changed', (_manager, other) => {
            if (other.uuid !== this.uuid)
                this._rebuildSoon();
        });
        on(St.ThemeContext.get_for_stage(global.stage), 'notify::scale-factor', () => this._rebuildSoon());
        for (const signal of ['restacked', 'in-fullscreen-changed', 'window-entered-monitor', 'window-left-monitor'])
            on(global.display, signal, () => this._showSoon());
        for (const signal of ['showing', 'hidden'])
            on(Main.overview, signal, () => this._showSoon());
        for (const property of ['visible', 'y', 'translation-y'])
            on(Main.layoutManager.panelBox, `notify::${property}`, () => this._showSoon());
        on(global.workspace_manager, 'active-workspace-changed', () => this._showSoon());
        this._bus = Gio.DBusExportedObject.wrapJSObject(FACE, this);
        this._bus.export(Gio.DBus.session, PATH);
        this._rebuild();
        this._rebuildSoon();                    // the other extensions may still be on their way
    }

    disable() {
        for (const [what, id] of this._ids)
            what.disconnect(id);
        for (const id of this._timers)
            GLib.source_remove(id);
        this._timers.clear();
        if (this._later)
            global.compositor.get_laters().remove(this._later);
        this._later = 0;
        this._clear();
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
        for (const {button} of this._inBars) {
            if (button._gone)                   // its bar was taken down, and the button with it
                continue;
            button.destroy();
        }
        for (const {holder} of this._floating) {
            Main.layoutManager.removeChrome(holder);
            holder.destroy();
        }
        this._inBars = [];
        this._floating = [];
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

    _addToBar(box, height, what, monitor) {
        const button = makeButton(this, what, () => monitor.index);
        button.set_width(Math.round(height * SHAPE));
        button.connect('destroy', () => (button._gone = true));
        box.add_child(button);                  // the last place, at the right end
        this._inBars.push({button, what, monitor});
    }

    _rebuild() {
        this._clear();
        const corner = this._settings.get_boolean('corner'), bar = this._settings.get_boolean('bar');
        const monitors = Main.layoutManager.monitors, primary = Main.layoutManager.primaryMonitor;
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
                this._addToBar(one._rightBox, one.geom?.innerSize || one.height, top ? 'corner' : 'window list', one.monitor);
                if (top)
                    topped.add(one.monitor.index);
            }
        });
        attempt("GNOME's Window List", () => {
            const lists = Main.extensionManager.lookup(WINDOW_LIST)?.stateObj?._windowLists;
            for (const list of bar && lists || [])
                this._addToBar(list.get_first_child(), list.height, 'window list', list._monitor);
        });
        attempt('the top bar', () => {
            if (!corner || taken || !primary || !Main.panel.visible || !Main.layoutManager.panelBox.visible && !primary.inFullscreen)
                return;
            this._addToBar(Main.panel._rightBox, Main.panel.height, 'corner', primary);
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
        const high = topBar ? Main.panel.height : Math.round(HEIGHT * size * scale), wide = topBar ? Math.round(high * SHAPE) : Math.round(WIDTH * size * scale);
        // Beside the buttons of a full-size window. Where a top bar can come back, the place is chosen in _show()
        const connector = this._connector(monitor), holder = makeHolder(connector.startsWith('Meta-'));
        const button = makeButton(this, 'corner', () => monitor.index);
        button.set_size(wide, high);
        (holder.bin ?? holder).set_child(button);
        Main.layoutManager.addTopChrome(holder);
        const beside = Math.min(this._settings.get_int('distance') * scale, monitor.width - wide);
        // Over a film or a game it is invisible until the mouse comes to its place
        button.connect('notify::hover', () => this._show());
        this._floating.push({holder, button, monitor, topBar, connector, wide, beside});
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
        for (const {holder, button, monitor, topBar, wide, beside} of this._floating) {
            const full = monitor.inFullscreen;
            holder.visible = !Main.overview.visible && (full ? this._settings.get_boolean('fullscreen') : !(topBar && bar));
            holder.set_position(monitor.x + monitor.width - wide - (topBar && full ? 0 : beside), monitor.y);
            holder.opacity = full && !button.hover ? 0 : 255;
        }
    }

    // --- the report, for the settings window ---

    Report() {
        const lines = [`Depth Gadget ${this.metadata['version-name']}, GNOME ${Main.sessionMode.currentMode}, ${GLib.get_os_info('PRETTY_NAME')}`];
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
                lines.push(`  button, floating on ${connector}: ${holder.visible ? holder.opacity ? 'seen' : 'waits for the mouse' : 'not needed now'}${holder.visible ? `, at ${place(button)}` : ''}`);
            for (const members of piles(monitor.index)) {
                const w = members.at(-1), r = w.get_frame_rect();
                lines.push(`  ${name(w)}${members.length > 1 ? ` and ${members.length - 1} more of it` : ''}: ${r.width}x${r.height} at ${r.x},${r.y}${w.is_fullscreen() ? ', full screen' : isMaximized(w) ? ', maximized' : ''}${w.has_focus() ? ', has the keyboard' : ''}`);
            }
        }
        return [...lines, '', 'What happened:', ...this._log].join('\n');
    }
}
