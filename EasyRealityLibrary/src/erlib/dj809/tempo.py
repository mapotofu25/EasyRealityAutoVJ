import numpy as np
def pulse(x,sr,bpm):
 h=round(.005*sr)
 v=x[:len(x)//h*h].reshape(-1,h)
 low=np.convolve(v.mean(1)**2,np.ones(8)/8,'same')
 db=10*np.log10(low+1e-9)
 onset=np.maximum(0,db[6:]-db[:-6])*np.clip((db[6:]-np.percentile(db,95)+14)/10,0,1)
 if len(onset)<40*sr/h or np.max(onset)<1e-6:return 1.,1.
 lag=60*sr/h/bpm
 q=np.interp(np.arange(0,len(onset),lag/32),np.arange(len(onset)),onset)
 q=q[:len(q)//512*512].reshape(-1,512)
 m=q.reshape(-1,8,64).mean(1)
 m=sum(np.roll(m,k,axis=1) for k in range(-3,4))
 a=m.max(1);b=np.roll(m,32,axis=1)[np.arange(len(m)),m.argmax(1)]
 return float(b.sum()/max(a.sum(),1e-6)),float(np.mean(b[a>=np.median(a)]/(a[a>=np.median(a)]+1e-6)))

def correct(x,sr,g):
 bpm=g['bpm']
 if not 190<=bpm<=224 or g.get('segments'):return g
 peaks=g.get('peaks') or []
 slow=max([v for t,v in peaks if abs(t-bpm/2)<.6] or [0])
 fast=max([v for t,v in peaks if abs(t-bpm)<.6] or [0])
 if not fast or slow<.88*fast:return g
 ratio,strong=pulse(x,sr,bpm)
 if ratio>=.40 or strong>=.45:return g
 return dict(g,bpm=bpm/2,beat_len=120/bpm,original_bpm=bpm,alternate_ratio=ratio)
