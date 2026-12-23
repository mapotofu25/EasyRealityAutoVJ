import numpy as np
def measure(y,sr,t,bl):
 h=round(.02*sr);n=round(bl*8*sr)//h
 f=np.stack([y[round(sr*(t+bl*8*j)):round(sr*(t+bl*8*j))+n*h].reshape(n,h) for j in range(4)])
 v=abs(np.fft.rfft(f*np.hanning(h),axis=-1))
 db=lambda a:10*np.log10(np.mean(a*a,axis=(1,2))+1e-10)
 flux=np.maximum(0,np.diff(np.log1p(v[:,:,4:200]),axis=1)).mean(2)
 peak=(flux>np.roll(flux,1,1))&(flux>np.roll(flux,-1,1))&(flux>np.percentile(flux,80))
 return np.stack([db(f),db(v[:,:,1:4]),db(v[:,:,4:40]),db(v[:,:,40:200]),peak.sum(1),np.mean(flux,axis=1)*100])

def candidates(x):
 bl=60/x['bpm'];sec=x['sections']
 for j in range(1,len(sec)-1):
  t,u,k,y=sec[j][:4]
  if k!='build' or sec[j-1][2]!='breakdown' or sec[j+1][2]!='drop':continue
  if abs((u-t)/bl-32)>.1 or t<31.99*bl or sec[j-1][1]-sec[j-1][0]<31.99*bl or y>=60:continue
  if any(t<m['start']+(m['beats']+32)*bl-.02 and u>m['start']+.02 for m in x['marks']):continue
  yield j
def steady(x,y,sr):
 y=np.asarray(y,dtype='float32')
 if y.ndim==2:y=y.mean(1)
 bl=60/x['bpm'];found=[]
 for j in candidates(x):
  t=x['sections'][j][0]
  a=measure(y,sr,t,bl);b=measure(y,sr,max(0,t-32*bl),bl)
  delta=a[:,2:].mean(1)-a[:,:2].mean(1)
  if (abs(a[0].mean()-b[0].mean())<2 and abs(np.median(a[1])-np.median(b[1]))<3
      and np.ptp(a[0])<3 and np.ptp(a[3])<3 and delta[0]<1 and delta[1]<2 and delta[3]<1
      and delta[4]<3 and a[5,2:].mean()<1.08*a[5,:2].mean()
      and a[5].mean()<1.12*b[5].mean()):
   found.append(j)
 return found
