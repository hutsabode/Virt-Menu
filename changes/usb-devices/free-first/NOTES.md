# USB list: free devices first, and longer

Patch `usb-free-first.patch`, made against 1.33.0 (wip/next-source.tar.gz of 25 December, 02:57 UTC).
The owner asked: "show me a list with all usb devices with the free at the top and make it extend further down".

- Order (`usb.order`): free, in this VM, used by Ubuntu, in another VM, not plugged in. By name within each.
- New state "Ubuntu uses it": keyboard, mouse, Bluetooth, a network connection in use, mounted drives. These can still be added, with the same questions as before.
- The heading also counts the free ones.
- Height (`usb_panel.py`, `PageBox` in `screens.py`): the list takes all spare height below the picture, down to Advice. It scrolls beyond that.
  At least 1.5 lines show in a small window, so that the messages under the list stay in sight.
- A chosen device that moves in the list after Add or Remove is scrolled into sight.
- How devices are added and removed has not changed.
- Checked in the window with made-up devices, not with real USB hardware.
- Tests: one failure, `test_a_disc_whose_list_of_editions_is_empty_is_called_damaged`, because 7z is missing on the test computer. It is not related.
- README and tests are in the patch. The version number is not changed.
