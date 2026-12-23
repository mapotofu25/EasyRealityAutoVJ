"""Distinguish a repeating eight-beat bass figure from a sustained release."""
import numpy as np
from .buildup06 import pulse
from .flat47 import measure

def candidates(rows,beat):
 # Evaluate every substantial interior release across the whole track.
 for i in range(1,len(rows)-1):
  r=rows[i]
  if r['type']!='drop' or (r['t1']-r['t0'])/beat<31.95:continue
  if r.get('dip_beats') or r.get('energy_dips') or r.get('tier_locked'):continue
  yield i

def corr(v,k):
 a=v[:-8*k];b=v[8*k:]
 a=a-a.mean();b=b-b.mean()
 return float(a@b/max(1e-9,np.linalg.norm(a)*np.linalg.norm(b)))

def review(rows,x,sr,grid):
 if grid.get('segments') or grid.get('manual'):return []
 beat=60/grid['bpm'];out=[]
 for i in candidates(rows,beat):
  prev,cur,nxt=rows[i-1:i+2]
  b=pulse(x,sr,cur['t0'],beat)
  if b is None:continue
  contrast=lambda v:float(np.ptp(v.reshape(32,8).mean(0)))
  # Cross-check the weak single-beat accent against other releases in this track.
  if contrast(b)>3 or corr(b,8)<.45 or max(corr(b,1),corr(b,4))>.25 or np.ptp(b.reshape(4,-1).mean(1))>2:continue
  # Do not change a long release unless the remaining windows agree.
  if any((z:=pulse(x,sr,st,beat)) is None or contrast(z)>3 or corr(z,8)<.45 or max(corr(z,1),corr(z,4))>.25 for st in np.arange(cur['t0']+16*beat,cur['t1']-31.95*beat,16*beat)):continue
  anchors=[r for r in rows if r['type']=='drop' and r['energy']>=cur['energy']+.04 and r['t1']-r['t0']>=31.95*beat]
  strong=[z for r in anchors if (z:=pulse(x,sr,r['t0'],beat)) is not None and contrast(z)>5 and corr(z,1)>.45]
  if len(strong)<2:continue
  mono=x.mean(1) if x.ndim==2 else x
  def rising(r):
   level,low,mid,high,peaks,flux=measure(mono,sr,r['t0'],beat)
   return bool(high[-2:].mean()-high[:2].mean()>1 or mid[-2:].mean()-mid[:2].mean()>1 or flux[-2:].mean()>1.12*flux[:2].mean() or peaks[-2:].mean()>1.35*peaks[:2].mean())
  out.append((i,'groove'))
  if prev['type']!='build' and nxt['type']!='build':continue
  def check(r):
   return r['type']=='build' and abs((r['t1']-r['t0'])/beat-32)<.06 and not r.get('tier_locked') and not rising(r)
  a=pulse(x,sr,prev['t0'],beat) if check(prev) else None
  c=pulse(x,sr,nxt['t0'],beat) if check(nxt) else None
  if a is not None and contrast(a)<3 and prev['energy']<.55 and b.mean()-a.mean()>3 and i>=2 and rows[i-2]['type']=='breakdown':
   out.append((i-1,'breakdown'))
  if c is not None and contrast(c)>5 and corr(c,1)>.5 and i+2<len(rows) and rows[i+2]['type']!='drop' and np.ptp(c.reshape(4,-1).mean(1))<3:
   out.append((i+1,'groove'))
 return out
