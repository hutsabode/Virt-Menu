# A VM's own screens on the monitors at its own card (on the 1.50.5 source)

The user put screens of win11-2 on the NVIDIA and AMD monitors, and nothing changed. That was ours: wall.plan() dropped every screen of a VM on a monitor at that same VM's card, and the page for one VM ignored it.

- Such a monitor now shows the chosen screen, through the helper like any other lent monitor (lend.OwnScreen). No new helper is needed.
- It never shows the monitor's own screen on itself, which would be a picture of a picture. The place on the VM's desktop decides that, and it is looked at before every picture. If the place stays unknown for 6 seconds, the monitor is given back and the status line says why.
- It is only a picture: mouse and keys on it do nothing, because the VM has one mouse pointer. The page says so when the monitor is selected, and points to "Make it the main screen".
- The page also says that such a monitor shows the VM's own desktop until another screen is put on it.

Tested: all unit tests (412, 525 and 428 in three parts), and the whole program with an invented VM with four monitors: another screen is sent, the same screen ends at once, from the page of all screens and from the page of one VM.
Not tested: Windows, real cards.
