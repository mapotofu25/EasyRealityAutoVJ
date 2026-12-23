import numpy as np
def features(x,sr,t,beat,n):
 # Half-beat harmonic profile, kick and broadband level
 length=round(sr*beat/2)
 hz=np.fft.rfftfreq(length,1/sr)
 win=np.hanning(length)
 v=np.asarray([x[int(round(sr*(t+j*beat/2))):int(round(sr*(t+j*beat/2)))+length] for j in range(n*2)])
 spec=abs(np.fft.rfft(v*win))**2
 def db(lo,hi):return 10*np.log10(np.maximum(1e-12,spec[:,(hz>=lo)&(hz<hi)].sum(1)*2/length**2/.375))
 mask=(hz>240)&(hz<2400)
 bins=np.rint(69+12*np.log2(hz[mask]/440)).astype(int)
 p=spec[:,mask]
 chroma=np.stack([p[:,bins%12==i].sum(1) for i in range(12)],1)**.5
 chroma/=np.maximum(np.linalg.norm(chroma,axis=1,keepdims=True),1e-10)
 return np.stack([db(20,125),db(125,2000),db(20,16000)],1),chroma

def similarity(a,b):
 a=a-a.mean(axis=1,keepdims=True);b=b-b.mean(axis=1,keepdims=True)
 return float((a*b).sum()/max(1e-8,np.linalg.norm(a)*np.linalg.norm(b)))

def refine(rows,x,sr,grid,tier):
 if grid.get('segments') or grid.get('manual'):return rows,[]
 beat=60/grid['bpm']
 out=[];events=[]
 def bars(row):return (row['t1']-row['t0'])/beat
 def part(row,t,u,k,e):
  return dict(row,t0=t,t1=u,type=k,energy=e,tier=tier(e))
 for row in rows:
  if (not out or row['type']!='breakdown' or abs(bars(row)-32)>.05 or
      out[-1]['type'] not in ('drop','chorus') or out[-1]['energy']<.72 or
      abs(bars(out[-1])-32)>.05 or any(a.get(z) for a in [row,out[-1]] for z in ('dip_beats','energy_dips','tier_locked'))):
   out.append(row);continue
  prev=out[-1];t=prev['t0'];u=row['t1']
  if (t+64*beat)*sr>len(x)-2 or t<16*beat:
   out.append(row);continue
  def sample(start,n):
   y=x
   if x.ndim==2:
    j=round(start*sr)
    y=x[j:j+round(n*beat*sr)+4].mean(1);start=0.
   return features(y,sr,start,beat,n)
  v,c=sample(t,64)
  # Eight-beat windows. Only move a boundary when the bass clearly
  # continues across it and drops on a later phrase.
  low=v[:,0].reshape(8,16).mean(1)
  power=v[:,2].reshape(8,16).mean(1)
  cut=int(np.argmax(low[4:7]-low[5:]))+5
  if not (low[cut-1]-low[cut]>=12 and min(low[3:cut])-max(low[cut:])>=10
          and np.ptp(low[3:cut])<4 and np.ptp(power[3:cut])<3
          and low[3]>-28 and min(power[3:cut])-max(power[cut:])>2):
   out.append(row);continue
  edge=t+cut*8*beat
  out.pop()
  details=dict(old=row['t0'],end=u,start=t,edge=edge,low_db=low.round(2).tolist(),theme=False)
  # Check for a preceding repeated motif that continues into the first half,
  # then a different 32-beat theme repeated from a bass-light passage.
  theme=False
  if cut==6 and low[2]-low[1]>1 and power[2]-power[1]>1:
   before,h=sample(t-16*beat,16)
   continuation=similarity(h,c[:32])
   if continuation>.76 and similarity(c[:32],c[32:64])<.6 and before[:,0].mean()<low[0]-7:
    for a in rows:
     if a['t0']+32*beat>t+.01:break
     if a['type'] not in ('intro','verse','build','breakdown','groove','chorus'):continue
     earlier,m=sample(a['t0'],32)
     scores=[similarity(c[32+j:64+j],m[j:j+32]) for j in (0,32)]
     if min(scores)>.84 and earlier[:,0].mean()<low[2]-8 and np.mean(np.std(m,axis=0))>.06:
      details.update(theme=True,source=a['t0'],similarity=scores,continuation=continuation)
      theme=True;break
  if theme:
   delta=float(np.clip(power[2:6].mean()-power[:2].mean(),0,5))
   # Preserve the previous average on the original 32 beats.
   offset=min(.04*delta,1-prev['energy'])
   out.extend([part(prev,t,t+16*beat,'groove',prev['energy']-offset),
               part(prev,t+16*beat,edge,'chorus',prev['energy']+offset)])
  else:
   out.append(part(prev,t,edge,prev['type'],prev['energy']))
  out.append(part(row,edge,u,'breakdown',row['energy']))
  events.append(details)
 return out,events
