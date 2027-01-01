from common import *
for i, (n, c) in enumerate(zip("ABCDE", ["red", "green", "blue", "orange", "purple"])): win(n, 200 + 90*i, 150 + 60*i, 700, 400, c); time.sleep(.5)
for n in "VXYZ": win(n, 2300, 200, 800, 500, "teal"); time.sleep(.5)
time.sleep(1)
js("for (const t of 'VXYZ') W(t).move_to_monitor(1); 1"); time.sleep(1)
js("W('B').set_maximize_flags?.(3); W('D').maximize?.(); W('E').make_fullscreen(); W('X').make_fullscreen(); W('Y').maximize(); 1"); time.sleep(1)
js("W('C').activate(0); W('Z').activate(0); 1"); time.sleep(.6)
print(report()); shot("a")
m0, m1 = js("order(0)"), js("order(1)"); print(m0, m1)
# one spot on the main monitor, in the corner itself
move(1917, 2)
for rnd in range(2 * len(m0)):
    press(); k = (rnd + 1) % len(m0); check(f"main {rnd+1}", js("order(0)+' '+keys()"), m0[k:] + m0[:k] + " " + m0[k])
check("other monitor untouched", js("order(1)"), m1)
move(1700, 500); move(3500, 500); move(3840 - 260, 10); time.sleep(.3); print(js("global.get_pointer()"))
for rnd in range(2 * len(m1)):
    press(); k = (rnd + 1) % len(m1); check(f"second {rnd+1}", js("order(1)+' '+keys()"), m1[k:] + m1[:k] + " " + m1[k])
js("W('X').activate(0); 1"); time.sleep(.5); move(3000, 600); shot("full"); move(3840 - 260, 10); shot("fullhover"); move(3000, 600)
print(report()); print("BAD", bad)
for p in ps: p.kill()
time.sleep(1); shot("bare")
