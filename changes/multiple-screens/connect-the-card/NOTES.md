# connect-the-card, on 1.50.10

The user's trouble is the monitor at the NVIDIA card. Our two cards go through the same code. The difference in the log is that the VM with the NVIDIA card never told of its monitors.
Direct Access is content with helper 2.5.1, but lending a monitor needs 2.7.0. So a VM can show its picture everywhere while its monitors are missing here, and nothing said why. That is the
likely cause, not a proven one: the version of that VM's helper is not in the log.

- The page asks such a helper for its version in the background, and names it with the one that is needed.
- Click a monitor that can't show anything: the reason comes first, with a green button beside it. "Connect <VM>" leads to its page Mouse and keyboard, and "Start <VM>" starts it.
- Show asks "Start <VM>?" again when the VM of a chosen monitor is off. It compared with a state that doesn't exist ("off" instead of "shut off"), so the question never came.

Tested: unit tests, and the whole program with a made-up card: the reason, both ways, the question and an old version. Not tested: real Windows, real cards.
