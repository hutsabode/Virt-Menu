import numpy as np, sys
for n in sys.argv[1:]:
    b=open(f'/tmp/{n}.wav','rb').read(); i=b.find(b'data'); d=b[i+8:]; x=np.frombuffer(d[:len(d)//8*8],'<f4').reshape(-1,2).astype(float)
    L,R=x.T; on=np.flatnonzero(abs(L)>.05)[0]; rr=np.flatnonzero(abs(R)>.02); 
    if not len(rr): print(n,'nothing came back'); continue
    s=max(on,rr[0])+48000; end=on+48000*8
    y=R[s:end]; a=np.percentile(abs(y),99); r=abs(y[2:]-2*np.cos(2*np.pi/48)*y[1:-1]+y[:-2])/a; k=np.flatnonzero(r>.02); ev=(1+np.count_nonzero(np.diff(k)>96)) if len(k) else 0
    def cl(c,frm): 
        q=np.flatnonzero(abs(c[frm:])>.05)+frm; return q[np.r_[True,np.diff(q)>9600]] if len(q) else q
    g=on+48000*9+4800; l,q=cl(L,g),cl(R,g+7200); dl=[q[q>p][0]-p for p in l if (q>p).any()]
    print(f"{n:8s} breaks/s {ev/(len(y)/48000):6.2f}  round trip ms", np.round(np.array(dl)/48,1))
