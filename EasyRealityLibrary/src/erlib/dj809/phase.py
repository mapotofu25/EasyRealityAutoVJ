import numpy as np
def strength(y,sr,bl,an,d):
 beat=np.arange(an%bl,d,bl)
 db=10*np.log10(y+1e-8)
 x=np.clip(db-np.percentile(db,90,axis=0),-38,10)
 slices=np.searchsorted((np.arange(len(x))+.5)*2048/sr,np.r_[beat,d])
 cs=np.vstack([np.zeros(x.shape[1]),x.cumsum(0)])
 a=np.diff(cs[slices],axis=0)/np.maximum(1,np.diff(slices)[:,None])
 s=np.zeros(len(beat))
 m=np.vstack([np.zeros(8),a.cumsum(0)])
 for n,w in [(2,.2),(4,.5),(8,.3)]:
  if len(a)<2*n:continue
  delta=abs(m[2*n:]-2*m[n:-n]+m[:-2*n])/n
  s[n:len(beat)-n+1]+=w*(delta.mean(1)*.65+.35*delta[:,:2].mean(1))
 return beat,s
def raw(x,sr,grid):
 n=2048
 y=abs(np.fft.rfft(x[:len(x)//n*n].reshape(-1,n)*np.hanning(n)))**2
 hz=[30,90,180,350,700,1400,2800,5600,12000]
 a=np.array([y[:,round(l*n/sr):round(h*n/sr)].sum(1) for l,h in zip(hz,hz[1:])]).T
 return strength(a,sr,grid['beat_len'],grid['anchor'],len(x)/sr)
