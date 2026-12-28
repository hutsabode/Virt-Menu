# The window of Virt Menu: lists on the right, everything else in the left window

`left-window.patch` goes on top of `virtmenu/wip/next-source.tar.gz` (1.44.0, with the State column fix), with `patch -p1`. `all-vms-buttons.patch` is the older part, which is in that source already.

- **Right, on every page:** the list of VMs with Launch and the eight buttons, and the column about the VM that has the cursor. A click only chooses. Launch starts and opens. This VM and Enter open the screen without starting.
- **Left window:** `ui.WindowFrame` around `App.main`. Same size on every page. No shadow or round corners while a display shows, because of the picture and the speed.
- **Computer, new VMs, and networks of several computers** have their menu inside the left window (`Menu.make_page_menu`). Networking and Computer have the information under the page (`overview.py`, new).
- **Below the frame:** the line to ask the AI, its answers and the advice (`AdvicePanel`), always the same height. The setting `advice_on_screen` is gone.
- **Questions, warnings, forms and the choice of files** are cards in the left window (`cards.py`, new). `ask_card()` and `file_card()` take the place of `Gtk.Dialog` and `Gtk.FileChooserDialog`.
- **Ways out:** the arrow, Close beside it, and Esc.
- **Gone:** the separate mode This VM with Display and Details in the title bar (`inside`, `open_mode`), Create and the start-at-boot buttons on the page of all VMs.

Tested in the real window under Xvfb with five VMs, light and dark. Not tested: a real AI model, MeshCentral computers, several connections, RDP and Direct Access displays, Wayland.

## The page of the AI

`ai-page.patch` goes on top of `left-window.patch`, with `patch -p1`.

- **AI** is the ninth button. `ai_room.py` (new) is the page. It is one widget that is kept, so typed words and an answer on its way survive other pages. The advice hides while it is open. The line to ask below the frame is gone.
- **A talk for each VM:** `App.talks`, see `AdvicePages.talk_about()`. They last until the program closes. From a new VM the button opens `ask|<draft>`.
- **`ui.roomy()` and `ui.narrow()`:** pages and rows of buttons that are too large scroll. Before, an XML editor or the steps of a new VM made the program's window larger.

## This VM as a switch, and Add hardware

`this-vm-switch.patch` goes on top of `wip/next-source.tar.gz` of 01:58 (1.44.0), with `patch -p1`.

- `Menu.live` is the switch, on at each start and not saved. `main_page()` is where Close leads: the screen of the VM with the cursor, or its information.
- `follows()` and `show_main()` go along with the cursor, after 300 ms, so that VMs which the arrow keys only pass are not connected. The keyboard stays in the list (`App.give_keys()`).
- The page of the AI, Networking, Computer, Input, Create and the remote desktops stay when the cursor moves.
- `make_add()` is the button below the column of the VM. Its line in that column is gone.
- GTK also sends `clicked` to the button of a group that goes out, so the four buttons check `get_active()`.

`shut-down-button.patch` goes on top of `this-vm-switch.patch`: Shut down beside Launch, see `Menu.stop_chosen()`.

## This VM the other way round

`this-vm-text.patch` goes on top of `wip/next-source.tar.gz` of 1.53.1, with `patch -p1`. This VM pressed is the information, and All VMs is lit while screens show. `Menu.live` still means that screens show, and is on at each start. `cursor_vm()` is unchanged. The line All VMs in the list no longer changes the switch.

`advice-folded.patch` goes on top of 1.54.0: the advice starts folded where a screen shows (`AdvicePages.on_screen()`, setting `advice_screens`). Pages keep the setting `advice`.

`click-shows-screen.patch` goes on top of 1.55.0: a left click on a running VM in the list always shows its screen (`OverviewPages.clicked_vm()`). Arrow keys, and clicks on VMs that are off, work as before.

`warnings-button.patch` goes on top of 1.64.0: the Advice panel is gone. `WarningsPage` in advice.py is a page of the left window. Its buttons (`door()`) are in each VM's row and in `warn_line` below other pages, see `place_warnings()`.

`send-key.patch` goes on top of the 1.65.0 source of 2026-12-28 11:16 UTC: Key is now Send Key, in the row below the screen. The words in that row can be cut short, so it no longer keeps the window wide.

`this-computer-screen.patch` goes on top of the 1.65.1 source of 2026-12-28 14:55 UTC: the line of this computer behaves like that of a running VM. `main_page()` is "desk" for it, see `shows_here()`. This VM shows the information.

this-computer-screen.patch, second part: the USB devices below this computer's own screen (`HostUsbPanel` in usb_panel.py, `look_here()` and `bring_back()` in usb.py).
Add brings a device back from every VM that has it, also from the settings. Remove opens a menu with the VMs and then is Add of that VM (`usb.add`), with its questions.
The button Warnings is now also in the row below this computer's screen and below remote desktops (`ScreenView.warns`), in place of the line at the bottom.
Tested with real clicks on made-up USB devices, light and dark, 1600 and 1162 wide. Not tested: real USB devices, the desktop's question about monitors.
