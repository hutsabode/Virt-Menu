# No bar at all
from common import *
for n in "ABC": win(n, 200, 150, 700, 400, "red"); time.sleep(.5)
js("Main.panel.hide(); Main.layoutManager.panelBox.hide(); 1"); time.sleep(1.2)
print("\n".join(report().split("\n")[3:9])); m = js("order(0)"); move(1700, 400); move(1920-260, 5)
for r in range(4): press(); k=(r+1)%3; check("no bar", js("order(0)+keys()"), m[k:]+m[:k]+m[k])
shot("nobar")
js("Main.layoutManager.panelBox.show(); Main.panel.show(); 1"); time.sleep(1); print("\n".join(report().split("\n")[3:7]))
js("Main.extensionManager.disableExtension('depth-gadget@hutsabode'); 1"); time.sleep(.5); print("left after turning off:", js("(()=>{let n=0; const go=a=>{if(a.name==='depth-gadget')n++; a.get_children().forEach(go)}; go(global.stage); return n})()"))
js("Main.extensionManager.enableExtension('depth-gadget@hutsabode'); 1"); time.sleep(1); print(report()[:60])
