// SPDX-License-Identifier: GPL-2.0-or-later
// The settings of AmigaGadget. GNOME opens this in a process of its own, so the report comes from the extension over the session bus.
import Adw from 'gi://Adw';
import Gdk from 'gi://Gdk';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Gtk from 'gi://Gtk';
import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

export default class DepthGadgetPreferences extends ExtensionPreferences {
    fillPreferencesWindow(window) {
        const settings = this.getSettings(), page = new Adw.PreferencesPage(), group = new Adw.PreferencesGroup();
        window._settings = settings;            // it has to live as long as the window
        const number = (title, subtitle, lower, upper, step) => new Adw.SpinRow({title, subtitle, adjustment: new Gtk.Adjustment({lower, upper, step_increment: step, page_increment: 5 * step})});
        // Nothing here counts before Apply is pressed: on the way to a number such as 175 there are 1 and 17. So the rows aren't bound to the settings, as they usually are.
        // The same words as in the Windows program
        const rows = {
            corner: new Adw.SwitchRow({title: 'Button in the upper right corner of each screen'}),
            bar: new Adw.SwitchRow({title: 'Button in the window list'}),
            fullscreen: new Adw.SwitchRow({title: 'Also over full-screen programs', subtitle: 'It appears when the mouse is at its place'}),
            size: number('Size in percent', 'Of all buttons', 1, 2000, 25),
            grow: new Adw.SwitchRow({title: 'The top bar gets higher with a larger button', subtitle: 'Otherwise the button there only gets wider. A Dash to Panel bar at the top keeps its height'}),
            'bar-distance': number('Distance from the right edge, in the top bar', 'On the main screen. 0 is the very corner, and the clock in the middle is as far as it goes', 0, 4000, 20),
            distance: number('Distance from the right edge, on the other screens', 'Those without a top bar. A small number can cover the close button of full-size windows', 0, 4000, 20),
        };
        const isNumber = key => rows[key] instanceof Adw.SpinRow;
        // What stands in a field counts from the first digit on, and not only when the cursor leaves it
        const shown = key => isNumber(key) ? Number.parseInt(rows[key].text) || 0 : rows[key].active, set = key => isNumber(key) ? settings.get_int(key) : settings.get_boolean(key);
        const fill = key => isNumber(key) ? rows[key].value = set(key) : rows[key].active = set(key);
        for (const key in rows) {
            fill(key);
            group.add(rows[key]);
        }
        page.add(group);

        const ask = method => Gio.DBus.session.call_sync('org.gnome.Shell', '/org/gnome/Shell/Extensions/DepthGadget', 'org.gnome.Shell.Extensions.DepthGadget', method,
            null, null, Gio.DBusCallFlags.NONE, 5000, null).deepUnpack()[0];
        const apply = new Gtk.Button({label: 'Apply', css_classes: ['suggested-action', 'title-3'], width_request: 180, height_request: 56, valign: Gtk.Align.CENTER});
        const line = new Gtk.Label({wrap: true, xalign: 0, hexpand: true, css_classes: ['title-4']});
        const applying = new Adw.PreferencesGroup(), beside = new Gtk.Box({spacing: 16});
        beside.append(apply);
        beside.append(line);
        applying.add(beside);
        page.add(applying);
        // Every number is possible. An odd one gets a warning
        const warning = () => shown('size') < 50 ? ' Careful: a button this small is hard to see and to hit.' : shown('size') > 400 ? ' Careful: a button this large covers much of the screen.' : '';
        const changed = () => (line.label = Object.keys(rows).some(key => shown(key) !== set(key)) ? `Not applied yet.${warning()}` : '');
        let later = 0;
        const applyNow = () => {
            for (const key in rows) {
                if (isNumber(key))
                    rows[key].update();         // what was typed counts, also while the cursor is still in the field
                if (shown(key) !== set(key))
                    isNumber(key) ? settings.set_int(key, shown(key)) : settings.set_boolean(key, shown(key));
            }
            Gio.Settings.sync();
            line.label = 'Applied.';
            if (later)
                GLib.source_remove(later);
            later = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 300, () => {        // the buttons have changed by then, and the extension itself says how large they are
                later = 0;
                try {
                    const sizes = ask('Sizes');
                    line.label = `Applied. ${sizes ? `The buttons are now: ${sizes}.` : 'No button is shown now.'}${warning()}`;
                } catch {                       // after an update GNOME keeps the old version until the next sign-in, and that doesn't know Sizes
                    line.label = `Applied. Version ${this.metadata['version-name']} starts when you sign out and in once.`;
                }
                return GLib.SOURCE_REMOVE;
            });
        };
        for (const key in rows)
            rows[key].connect(isNumber(key) ? 'changed' : 'notify::active', changed);
        apply.connect('clicked', applyNow);
        // Enter in a number's field does the same as Apply
        const enter = new Gtk.EventControllerKey({propagation_phase: Gtk.PropagationPhase.CAPTURE});
        enter.connect('key-pressed', (_controller, key) => {
            const focus = window.get_focus();
            if (![Gdk.KEY_Return, Gdk.KEY_KP_Enter].includes(key) || !(focus instanceof Gtk.Text) || !focus.is_ancestor(group))
                return false;
            applyNow();
            return true;
        });
        window.add_controller(enter);
        window.connect('close-request', () => {
            if (later)
                GLib.source_remove(later);
            return false;
        });

        const debug = new Adw.PreferencesGroup(), box = new Gtk.Box({spacing: 12, margin_bottom: 12});
        const report = new Gtk.Button({label: 'Debug report'}), copy = new Gtk.Button({label: 'Copy', sensitive: true});
        const text = new Gtk.TextView({editable: false, monospace: true, wrap_mode: Gtk.WrapMode.WORD_CHAR, top_margin: 8, left_margin: 8});
        const scrolled = new Gtk.ScrolledWindow({child: text, min_content_height: 260, visible: false});
        const make = () => {
            let said;
            try {
                said = ask('Report');
            } catch (e) {
                said = `AmigaGadget ${this.metadata['version-name']} does not run in GNOME now. After installing it, sign out and in once.\n${e.message}`;
            }
            text.buffer.text = said;
            scrolled.visible = true;
            return said;
        };
        report.connect('clicked', make);
        // One press is enough: Copy makes the report, too
        copy.connect('clicked', () => {
            window.get_clipboard().set(make());
            copy.label = 'Copied';
            GLib.timeout_add(GLib.PRIORITY_DEFAULT, 2000, () => {
                copy.label = 'Copy';
                return GLib.SOURCE_REMOVE;
            });
        });
        box.append(report);
        box.append(copy);
        debug.add(box);
        debug.add(scrolled);
        page.add(debug);
        window.add(page);
        window.set_default_size(760, 800);
    }
}
