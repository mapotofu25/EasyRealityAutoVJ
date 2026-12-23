"""Detect a rising, intermittent bass phrase before sustained bass release."""
import numpy as np

def bass_envelope(x,sr,beat):
    if x.ndim==2:
        x=x.mean(axis=1)
    n=round(sr*beat/4)
    offsets=np.rint(np.arange(256)*sr*beat/4).astype(int)
    if len(x)<offsets[-1]+n-1:
        return None
    frames=np.take(x,np.minimum(offsets[:,None]+np.arange(n),len(x)-1))
    f=np.fft.rfftfreq(n,1/sr)
    p=abs(np.fft.rfft(frames)/n)**2
    return 10*np.log10(p[:,(f>=30)&(f<=160)].sum(1)+1e-10)

def refine(rows,beat,fetch,sr):
    result=[list(a) for a in rows]
    notes=[]
    for i in range(1,len(rows)-1):
        t,u,k,y=rows[i]
        a,b,h,v=rows[i+1]
        if not (rows[i-1][2]=='build' and k==h=='drop' and
                abs(rows[i-1][1]-t)<.003 and abs(u-t-32*beat)<.003 and
                abs(a-u)<.003 and b-a>=32*beat-.003 and 72<=y<v-5 and v>=85):
            continue
        env=bass_envelope(fetch(t,a+32*beat),sr,beat)
        if env is None or not np.isfinite(env).all():
            continue
        first,release=np.split(env,2)
        rise=first[64:].mean()-first[:64].mean()
        spread=np.percentile(first,90)-np.percentile(first,10)
        floor=np.percentile(release,10)-np.percentile(first,10)
        if rise>=3 and spread>=10 and floor>=5 and release.std()<2.5 and release.mean()>first.mean()+1:
            result[i][2:]=['build',71.0]
            notes.append(dict(start=t,end=u,rise_db=round(float(rise),2),
                              floor_gain_db=round(float(floor),2),previous_energy=y))
    return result,notes
