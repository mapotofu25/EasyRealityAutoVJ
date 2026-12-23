import numpy as np
def estimate(x,sr):
 h=round(sr*.005);n=len(x)//h
 if n<sr/h*40:return []
 a=x[:n*h].reshape(-1,h).astype('float32')
 v=np.stack([np.mean(a*a,axis=1),np.mean(a,axis=1)**2,np.mean(np.diff(a,axis=1)**2,axis=1)])
 v=np.sqrt(np.maximum(0,np.cumsum(v.astype(float),axis=1)[:,5:]-np.cumsum(v.astype(float),axis=1)[:,:-5]))
 onset=np.maximum(0,v[:,5:]-v[:,:-5])
 onset=np.minimum(2,onset/(np.percentile(onset,98,axis=1)[:,None]+1e-8))
 y=onset.mean(axis=0);y-=y.mean()
 l=2**int(np.ceil(np.log2(4*n)))
 mag=abs(np.fft.rfft(y,l));scale=l*h/(60*sr)
 grid=np.arange(85,225,.05)
 def power(k):
  return np.interp(k*scale*grid,np.arange(len(mag)),mag)/max(1e-9,np.linalg.norm(y))
 z=np.stack([power(i) for i in (1,2,3,4)])
 c=z[0]+.6*z[1]+.45*z[2]+.35*z[3]
 q=[]
 for j in np.argsort(-c):
  if any(abs(grid[j]-p[0])<1 for p in q):continue
  q.append([round(float(grid[j]),2),round(float(c[j]),2),*np.round(z[:,j],2).tolist()])
  if len(q)==4:break
 return q

import numpy as np
def analysis(x,sr,candidates):
 hop=round(sr*.01)
 a=x[:len(x)//hop*hop].reshape(-1,hop)
 x=np.c_[a.mean(1)**2,np.mean(a*a,axis=1),np.mean(np.diff(a,axis=1)**2,axis=1)]
 x=np.log(x+np.maximum(x.mean(0)*.03,1e-10))
 x=x[2:]+x[1:-1]+x[:-2]
 x=x[4:]-x[:-4]
 x=np.clip(x/(x.std(0)+1e-6),-2,2)
 def test(z,bpm):
  def score(n):
   lag=60*sr*n/(hop*bpm)
   j=int(lag);k=lag-j
   if j+1>=len(z):return 0
   first=z[:-j-1];last=z[j:-1]*(1-k)+z[j+1:]*k
   return (first*last).sum()/max(1e-8,(first**2).sum()*(1-k+k*k))
  return np.round([score(n) for n in [1,2,4,8,16,32]],3)
 return [(bpm,test(x,bpm),np.array([test(z,bpm)[2:4].mean() for z in np.array_split(x,3)]).round(2)) for bpm in candidates]
def candidate(bpm,peaks):
 if not peaks or peaks[0][1]<32:return None
 alt=peaks[0][0]
 if abs(alt-bpm)<.6 and len(peaks)>1:
  second=peaks[1]
  if second[5]<35 or second[5]<3*max(second[2:5]):return None
  alt=second[0]
 if min(abs(alt-bpm*k) for k in (.5,1,2))<1:return None
 return alt
def decide(x,sr,bpm,peaks):
 alt=candidate(bpm,peaks)
 if not alt:return bpm
 (_,a,qa),(_,b,qb)=analysis(x,sr,[bpm,alt])
 steady=b[2:5].mean()>.32 and a[2:5].mean()<.16 and (qb>.16).sum()>=2 and min(qb)>.05
 long=b[4:6].min()>.4 and a[4:6].max()<.16 and b[2]>.18 and min(qb)>.03
 repeated=max(qa)<.04 and min(qb)>.16 and b[3]>.3 and b[4]>.4 and b[5]>.45
 return alt if steady or long or repeated else bpm
def revise(x,sr,grid,path=None):
 import beatgrid,scan_grid
 original=grid['bpm']
 if grid.get('manual') or grid.get('bpm_manual') or grid.get('anchor_manual') is not None:return grid
 peaks=estimate(x,sr)
 bpm=resolve_meter(x,sr,original,decide(x,sr,original,peaks),peaks)
 if not grid.get("segments"):
  from .meter77 import resolve
  bpm=resolve(path,x,sr,tag_meter(path,x,sr,bpm),analysis,meter)
 else:
  # Accept a cross-family correction only if it reconciles every local tempo.
  from .meter77 import resolve
  candidate_bpm=resolve(path,x,sr,bpm,analysis,meter)
  local=grid["segments"]
  if (candidate_bpm!=bpm and abs(candidate_bpm-1.5*bpm)<.01
      and abs(local[0]["bpm"]-candidate_bpm)<=.25
      and all(min(abs(seg["bpm"]-candidate_bpm*k) for k in (.5,1,2))<=.25 for seg in local)):
   bpm=candidate_bpm
   grid=dict(grid,segments=[])
 if bpm==original:return grid
 segments=grid.get('segments') or []
 if segments:
  if abs(segments[0]['bpm']-bpm)>.25 or any(min(abs(s['bpm']-bpm*k) for k in (.5,1,2))>.25 for s in segments):return grid
 mono,hz=beatgrid.resample(x,sr,beatgrid.SR_TARGET)
 f=beatgrid.features(mono,hz)
 env=beatgrid.onset_env(f,'mix')
 period=60/bpm
 base,conc=beatgrid.phase_of(f,env,period)
 phrase,contrast,_=beatgrid.phrase_phase(f,base,period)
 updated=dict(grid,bpm=bpm,bpm_auto=bpm,beat_len=period,base_anchor=float(base),
  anchor=float(base+phrase*period),phrase=int(phrase),contrast=float(contrast),
  phase_conc=float(conc),previous_bpm=original,bt=False,src='local')
 scan_grid.anchor_phase_fix(updated,dict(f=f,dur=len(x)/sr))
 return updated
import numpy as np
def meter(x,sr,bpm):
 hop=int(round(.005*sr))
 a=x[:len(x)//hop*hop].reshape(-1,hop)
 power=np.mean(a,1)**2
 env=np.convolve(power,np.ones(10)/10,mode='same')
 db=10*np.log10(env+1e-10)
 onset=np.maximum(0,db[8:]-db[:-8])*np.clip((db[8:]-np.percentile(db,95)+15)/10,0,1)
 lag=sr*60/(bpm*hop)
 pos=np.arange(0,len(onset)-1,lag/48)
 n=len(pos)//(48*32)
 if n<3:return [0.,0.,0.,0.,0.]
 v=np.interp(pos,np.arange(len(onset)),onset)[:n*1536].reshape(n,16,96)
 v=sum(np.roll(v,j,axis=2) for j in range(-5,6))/11
 z=v.mean(1);j=np.arange(n);peak=z.argmax(1)
 def around(offset):
  return np.max([z[j,(peak+offset+k)%96] for k in range(-3,4)],axis=0)
 main=around(0);sub=around(48)
 top=np.argsort(main)[-max(3,n//3):]
 ratio=sub[top]/(main[top]+1e-8)
 return [float(x) for x in [np.median(ratio),sub[top].sum()/(main[top].sum()+1e-8),np.mean(ratio<.4),np.median(main[top]),np.median(around(24)[top]/(main[top]+1e-8))]]
def resolve_meter(x,sr,original,proposed,peaks):
 # Revisit octave only for large upward corrections. A harmonic alone
 # does not establish that dancers follow every subdivision.
 if original>165 or proposed<190 or proposed<1.25*original:return proposed
 half=proposed/2
 strength=max((p[1] for p in peaks if abs(p[0]-half)<.2),default=0)
 if not peaks or strength<.50*peaks[0][1]:return proposed
 fast,slow=analysis(x,sr,[proposed,half])
 if min(slow[1][2:4])<.25 or slow[1][2:5].mean()<fast[1][2:5].mean()-.045:return proposed
 ratio,avg,_,_,_=meter(x,sr,proposed)
 if ratio>=.8 or avg>=.8:return proposed
 return half
def tag_meter(path,x,sr,bpm):
 if not path or (bpm<190 and not 110<=bpm<=120):return bpm
 try:
  import mutagen
  meta=mutagen.File(path,easy=True)
  tag=float(meta.get('bpm',[0])[0])
 except Exception:return bpm
 if 220<=tag<=240 and abs(tag-bpm*2)<=.25:
  _,score,thirds=analysis(x,sr,[2*bpm])[0]
  if min(thirds)>.3 and score[0]>.25 and score[1]>.3:return 2*bpm
 if bpm<190 or abs(tag*2-bpm)>.25:return bpm
 ratio,avg,*_=meter(x,sr,bpm)
 if 0<ratio<.70 and 0<avg<.70:return bpm/2
 return bpm
