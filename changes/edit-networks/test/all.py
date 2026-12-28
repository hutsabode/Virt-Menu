exec(open("/root/t/head.py").read())
def visit(when):
    for k,*_ in p.items():
        p.pick(k); spin(5,lambda:btn("Edit…") is not None); spin(.2); on=[btn(t) and btn(t).get_sensitive() for t in ("Edit…","Restart","Remove")]
        n=len(seen); real_ask=app.App.ask; app.App.ask=lambda s,*a,**k: seen.append(("ASK",)+a) and False      # every question is answered with Cancel
        said=[]
        for t in ("Restart","Remove","Edit…"):
            m=len(seen); next(b for b in every(p.side) if isinstance(b,Gtk.Button) and b.get_label()==t).clicked(); spin(4,lambda:len(seen)>m or p.now.startswith("edit:")); said.append(seen[m][0:2] if len(seen)>m else p.now)
            if t!="Edit…": spin(.6)
        app.App.ask=real_ask; ok(f"{when} {k}: all three work",on==[True]*3 and all(said) and len(said)==3,on,said); print("     ",said)
visit("with br0")
save("dev:docker0","docker0",method="manual",address="172.20.0.1/16"); ok("docker0 edited in the window","172.20.0.1/16" in sh("ip addr show docker0"),seen[-2:])
p.pick("dev:docker0"); spin(1.5); sh("import -window root /root/t/docker.png")
wifi.Wifi.cards=lambda s:[]; bridge.exists=lambda:False; 
for k in ("br0","wifi"):
    p.pick(k); spin(1); m=len(seen); btn("Edit…").clicked(); ok(f"{k} missing: button explains",btn("Remove").get_sensitive() and seen[m][0]=="MSG",seen[m:]); print("     ",seen[m:])
ok("no errors",not wrong); os._exit(0)
