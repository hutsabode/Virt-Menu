# Counts breaks in a recorded 1 kHz tone: x[n]-2cos(w)x[n-1]+x[n-2] is nil for a clean tone and jumps at every gap or click.
import numpy as np, sys, struct
for n in sys.argv[1:]:
    b=open(f'/tmp/{n}.wav','rb').read(); i=b.find(b'data'); x=np.frombuffer(b[i+8:][:(len(b)-i-8)//8*8],'<f4')[::2].astype(float)
    x=x[48000:]                                   # the first second may hold the start
    a=np.sqrt(2)*np.median([np.sqrt(np.mean(c**2)) for c in np.array_split(x,200)]) or 1e-9
    r=np.abs(x[2:]-2*np.cos(2*np.pi/48)*x[1:-1]+x[:-2])/a
    k=np.flatnonzero(r>0.02); ev=1+np.count_nonzero(np.diff(k)>96) if len(k) else 0
    silent=np.mean(np.abs(np.convolve(np.abs(x),np.ones(48)/48,'same'))<a*0.02)
    # noise in stretches without breaks: how clean the tone itself is
    best=[]
    for s in range(0,len(x)-4800,4800):
        c=x[s:s+4800]
        if (r[s:s+4798]>0.02).any(): continue
        t=np.arange(4800)/48000; M=np.c_[np.sin(2*np.pi*1000*t),np.cos(2*np.pi*1000*t),np.ones(4800)]
        e=c-M@np.linalg.lstsq(M,c,rcond=None)[0]; best.append(20*np.log10(np.std(e)/(a/2**.5)+1e-9))
    sec=len(x)/48000
    print(f"{n:14s} {sec:5.1f}s level {a:.3f} breaks/s {ev/sec:6.2f} silent {silent*100:5.1f}%  noise in clean parts {np.median(best) if best else float('nan'):.0f} dB")
