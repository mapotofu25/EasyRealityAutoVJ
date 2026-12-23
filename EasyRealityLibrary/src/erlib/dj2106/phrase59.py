from .flat47 import measure
import numpy as np
def inspect_phrase(x,y,sr):
 bl=60/x['bpm'];sec=x['sections'];out={}
 if y.ndim==2:y=y.mean(1)
 for j,(t,u,k,e,*_) in enumerate(sec[1:-1],1):
  prev=sec[j-1];nxt=sec[j+1]
  if abs((u-t)/bl-32)>.12 or (nxt[1]-u)/bl<31.88:continue
  if any(t<m['start']+(m['beats']+32)*bl-.02 and u>m['start']+.02 for m in x['marks']):continue
  restore=k=='break' and prev[2]=='build' and nxt[2]=='drop' and nxt[3]>=72 and 4*bl<1.31
  quiet=k=='build' and prev[2]=='breakdown' and nxt[2]=='groove' and e<55
  if not (restore or quiet):continue
  level,low,mid,high,peaks,flux=measure(y,sr,t,bl)
  def lift(v):return v[2]-np.mean(v[:2])
  if restore and lift(level)>1.2 and lift(mid)>1 and lift(high)>.8 and lift(peaks)>4 and level[2]-level[3]>1.5:
   out[j]='build'
  if quiet and np.ptp(level)<2.5 and low[-1]<low[0]+1 and lift(mid)<-1 and high[2]-high[-1]>2 and lift(high)>2:
   # Check beat-synchronous subdivision strength independently of brightness.
   h=round(.01*sr);sync=[]
   for n in range(4):
    p=round((t+8*bl*n)*sr);a=y[p:p+round(8*bl*sr)]
    spec=np.abs(np.fft.rfft(a[:len(a)//h*h].reshape(-1,h)*np.hanning(h),axis=1))
    f=np.maximum(0,np.diff(np.log1p(spec[:,2:100]),axis=0)).mean(1)
    r=np.arange(len(f))*h/sr/bl
    sync.append(max(abs(np.exp(2j*np.pi*r*m)@f)/(f.sum()+1e-8) for m in (2,4,8)))
   if max(sync[2:])<.1 and max(sync[2:])<=max(sync[:2]):out[j]='breakdown'
 return out
