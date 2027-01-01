// The settings of Depth Gadget. GNOME opens this in a process of its own, so the report comes from the extension over the session bus.
import Adw from 'gi://Adw';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Gtk from 'gi://Gtk';
import {ExtensionPreferences} from 'resource:///org/gnome/Shell/Extensions/js/extensions/prefs.js';

export default class DepthGadgetPreferences extends ExtensionPreferences {
    fillPreferencesWindow(window) {
        const settings = this.getSettings(), page = new Adw.PreferencesPage(), group = new Adw.PreferencesGroup();
        window._settings = settings;            // it has to live as long as the window
        const add = (row, key, property) => {
            settings.bind(key, row, property, Gio.SettingsBindFlags.DEFAULT);
            group.add(row);
        };
        const number = (title, subtitle, lower, upper, step) => new Adw.SpinRow({title, subtitle, adjustment: new Gtk.Adjustment({lower, upper, step_increment: step})});
        // The same words as in the Windows program
        add(new Adw.SwitchRow({title: 'Button in the upper right corner of each screen'}), 'corner', 'active');
        add(new Adw.SwitchRow({title: 'Button in the window list'}), 'bar', 'active');
        add(new Adw.SwitchRow({title: 'Also over full-screen programs', subtitle: 'It appears when the mouse is at its place'}), 'fullscreen', 'active');
        add(number('Size in percent', 'On screens without a top bar', 50, 400, 25), 'size', 'value');
        add(number('Distance from the right edge', 'On screens without a top bar. A small number can cover the close button of full-size windows', 0, 4000, 20), 'distance', 'value');
        page.add(group);

        const debug = new Adw.PreferencesGroup(), box = new Gtk.Box({spacing: 12, margin_bottom: 12});
        const report = new Gtk.Button({label: 'Debug report'}), copy = new Gtk.Button({label: 'Copy', sensitive: true});
        const text = new Gtk.TextView({editable: false, monospace: true, wrap_mode: Gtk.WrapMode.WORD_CHAR, top_margin: 8, left_margin: 8});
        const scrolled = new Gtk.ScrolledWindow({child: text, min_content_height: 260, visible: false});
        const fill = () => {
            let said;
            try {
                [said] = Gio.DBus.session.call_sync('org.gnome.Shell', '/org/gnome/Shell/Extensions/DepthGadget', 'org.gnome.Shell.Extensions.DepthGadget', 'Report',
                    null, null, Gio.DBusCallFlags.NONE, 5000, null).deepUnpack();
            } catch (e) {
                said = `Depth Gadget ${this.metadata['version-name']} does not run in GNOME now. After installing it, sign out and in once.\n${e.message}`;
            }
            text.buffer.text = said;
            scrolled.visible = true;
            return said;
        };
        report.connect('clicked', fill);
        // One press is enough: Copy makes the report, too
        copy.connect('clicked', () => {
            window.get_clipboard().set(fill());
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
        window.set_default_size(720, 640);
    }
}
