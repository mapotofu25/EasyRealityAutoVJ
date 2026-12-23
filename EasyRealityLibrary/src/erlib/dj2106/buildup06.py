import numpy as np
def pulse(x,sr,start,beat):
 # Beat-synchronous low-frequency envelope at 8 subdivisions per beat.
 i=round(sr*start)
 y=x[i:i+round(beat*32*sr)]
 if y.ndim==2:y=y.mean(1)
 h=round(beat*sr/8)
 if len(y)<h*250:return None
 y=np.interp(np.arange(h*256)*len(y)/(h*256),np.arange(len(y)),y).reshape(256,h)
 hz=np.fft.rfftfreq(h,1/sr)
 p=abs(np.fft.rfft(y*np.hanning(h),axis=1))[:,(hz>=30)&(hz<=145)]
 return 10*np.log10(1e-10+(p**2).sum(1)/h**2)

def candidates(rows,beat):
 for i in range(1,len(rows)-1):
  a=rows[i]
  if a['type']!='drop' or rows[i-1]['type']!='build' or a.get('dip_beats') or a.get('energy_dips'):continue
  if abs((a['t1']-a['t0'])/beat-32)>.05:continue
  j=i+1
  if rows[j]['type']=='break' and min(abs((rows[j]['t1']-rows[j]['t0'])/beat-k) for k in (2,4))<.05:j+=1
  if j==len(rows):continue
  b=rows[j]
  if b['type']=='drop' and (b['t1']-b['t0'])/beat>=31.95 and b['energy']>=.80 and b['energy']-a['energy']>=.055:
   yield i,j

def review(rows,x,sr,grid):
 if grid.get('segments') or grid.get('manual'):return []
 beat=60/grid['bpm']
 pairs=list(candidates(rows,beat))
 if len(pairs)<2:return []
 evidence={}
 for i,j in pairs:
  a,b=[pulse(x,sr,rows[k]['t0'],beat) for k in (i,j)]
  if a is None or b is None:continue
  def contrast(v):return np.ptp(v.reshape(32,8).mean(0))
  # The leading drum pattern changes to a sustained bass line on release.
  if contrast(a)<5 or contrast(a)-contrast(b)<1.5 or b.mean()-a.mean()<.75:continue
  end_drop=float(a[128:192].mean()-a[192:].mean())
  if j==i+1 and end_drop<2:continue
  evidence[i]=(a[:192],dict(start=rows[i]['t0'],release=rows[j]['t0'],pause=j>i+1,tail_loss=end_drop,bass_gain=float(b.mean()-a.mean())))
 result=[]
 for i,(a,info) in evidence.items():
  matches=[(float(np.corrcoef(a,b)[0,1]),k) for k,(b,other) in evidence.items() if i!=k and abs(other['start']-info['start'])>60*beat]
  if matches and max(matches)[0]>.56:
   corr,k=max(matches)
   result.append(dict(info,index=i,match=rows[k]['t0'],correlation=corr))
 return result
