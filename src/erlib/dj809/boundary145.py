import numpy as np
def evidence(e,y,beatdata,x,b):
 beat,s=beatdata
 novelty=np.interp(e[:-1],beat,s)
 change=np.r_[0,np.linalg.norm(np.diff(y[:,:-1],axis=0),axis=1)]
 score=np.clip(y[:,-1],-.2,.8)
 bars=np.log1p(novelty)
 # average strength of bar across surrounding phrases
 def shift(a,k):
  j=np.arange(len(a))+k
  return np.where((j>=0)&(j<len(a)),a[j.clip(0,len(a)-1)],np.median(a))
 def cyclic(a,k):
  return np.mean([shift(a,i*k) for i in (-3,-2,-1,1,2,3)],0)
 r=(bars-bars.mean())/max(.1,bars.std())
 p=cyclic(r,8)
 c=cyclic(r,4)
 pos=np.clip((np.arange(len(r))%8==1)*1.,0,1)
 local=np.maximum(shift(r,1),shift(r,-1))
 rise=np.r_[0,np.diff(x[:,0])]/12
 return np.column_stack([np.ones(len(r)),score,change,r,p,c,pos,local,np.clip(rise,-1,1),np.abs(rise).clip(0,1)])
def snap(e,pts,beatdata,b):
 # Partition already selects bar lines. A lead-in hit is not a new phrase.
 # Only allow an isolated, dominant off-grid change in irregular phrases.
 beat,s=beatdata
 if not len(pts) or len(beat)<6:return pts
 step=float(np.median(np.diff(beat)))
 if not np.isfinite(step) or step<=0:return pts
 edges=np.r_[0.,pts,e[-1]]
 limit=max(6.,3.*float(np.median(s)))
 shifts=np.zeros(len(pts),dtype=int)
 for i,t in enumerate(pts):
  left,right=(t-edges[i])/step,(edges[i+2]-t)/step
  if min(left,right)<=8.02:continue
  # Preserve short stops and standard 8/16/32/64-beat phrases, including runs.
  if any(abs(n/8-round(n/8))<.003 for n in (left,right)):continue
  j=int(np.searchsorted(beat,t-step*.5))
  if j<2 or j+2>=len(s) or abs(beat[j]-t)>.02*step:continue
  offset=1 if s[j+1]>s[j-1] else -1
  peak=s[j+offset]
  if (peak>limit and peak>2*s[j] and peak>1.5*max(s[j+2*offset],s[j-offset])):
   shifts[i]=offset
 return [float(t+shift*step) for t,shift in zip(pts,shifts)]

def partition(e,y,beatdata,x,b):
 # Favor common dance phrase lengths while allowing short interruptions.
 n=len(y)
 weights=np.array([-1.,1.,.15,.08,.15,.08,.05,.105,.17,.05])
 score=evidence(e,y,beatdata,x,b)@weights
 bonus=np.full(24,-.5)
 bonus[[0,1,3,5,7,11,15]]=[-.49,.09,.35,-.20,.635,.27,.58]
 dp=np.full(n+24,-np.inf)
 dp[24]=0
 prev=np.zeros(n,dtype=int)
 for j in range(1,n):
  costs=dp[j:j+24][::-1]+bonus
  if j<=24:costs[j-1]=(-1 if j<3 else 0)+(.45 if j in [8,9,16,17] else 0)
  prev[j]=costs.argmax()+1
  dp[j+24]=costs.max()+score[j]
 j=max(range(max(0,n-24),n),key=lambda j:dp[j+24]+(-1 if n-j<3 else 0))
 cuts=[float(e[-1])]
 while j>0:
  cuts.append(float(e[j]))
  j-=prev[j]
 if np.median(x[:,8])>-4 and np.median(x[:,6])>-10:return [0.]+cuts[::-1]
 return [0.]+snap(e,cuts[:0:-1],beatdata,b)+[float(e[-1])]

