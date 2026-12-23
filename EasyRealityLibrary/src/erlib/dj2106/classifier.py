from pathlib import Path
import numpy as np
root=Path(__file__).resolve().parent
def stats13(y,sr,sections):
 n=round(sr*.05)
 x=y[:len(y)//n*n].reshape(-1,n)
 low=[]
 for j in range(0,len(x),768):
  a=abs(np.fft.rfft(x[j:j+768]*np.hanning(n),axis=1)[:,2:9])**2
  low.extend(np.sum(a,axis=1))
 lo=10*np.log10(np.maximum(low,1.e-10))
 hi=np.percentile(lo,90);lo=np.maximum(lo,hi-55)
 def stats(sec):
  t,u=sec[:2];a=max(0,round(t*20));b=min(len(lo),round(u*20))
  v=lo[a:b]
  if len(v)<1:return [0,0,0]
  w=min(30,max(1,len(v)//2))
  delta=np.mean(v[:w])-np.mean(lo[max(0,a-w):a]) if a else 0
  return [round(float(delta),1),round(float(np.mean(v>hi-6))*100),round(float(np.mean(v[-w:])-np.mean(v[:w])),1)]
 return list(map(stats,sections))
def extract(x,a,s):
 h=round(s*.04)
 assert abs(len(a)/s-x['duration'])<.5
 f=np.abs(np.fft.rfft(a[:len(a)//h*h].reshape(-1,h)*np.hanning(h),axis=1)[:,:320])
 b=np.stack([10*np.log10(1e-5+(f[:,l:r]**2).mean(1)) for l,r in zip([1,4,10,30,80,160],[4,10,30,80,160,320])],1)
 flux=np.maximum(0,np.diff(np.log1p(f),axis=0,prepend=f[:1])).mean(1)
 z=np.c_[b,flux,b[:,0]-b[:,3],b[:,4]-b[:,2]]
 z=np.clip((z-np.median(z,0))/(z.std(0)+.0001),-4,4)
 rows=[]
 for (t,u,k,y,dip),ls in zip(x['sections'],x['localStats']):
  w=z[int(t*s/h):max(int(t*s/h)+1,round(u*s/h))]
  n=max(1,len(w)//4);p=t/x['duration'];lag=round(60/x['bpm']*s/h)
  pulse=[np.mean(w[l:,:2]*w[:-l,:2]) if len(w)>l else 0 for l in (lag,max(1,lag//2),lag*2)]
  rows.append(np.r_[w.mean(0),w.std(0),w[-n:].mean(0)-w[:n].mean(0),pulse,y,ls,dip,(u-t)*x['bpm']/60,p,t==0,abs(u-x['duration'])<.1])
 a=np.array(rows);prev=a[np.arange(len(a)).clip(1)-1];nxt=a[np.minimum(np.arange(len(a))+1,len(a)-1)]
 return np.c_[a,prev,nxt,a-prev,nxt-a]
def drum(x,a,s):
 h=round(s*.02);f=np.abs(np.fft.rfft(a[:len(a)//h*h].reshape(-1,h)*np.hanning(h),axis=1)[:,:200])
 z=np.log1p(f)
 flux=np.maximum(0,np.diff(z,axis=0,prepend=z[:1]))
 onset=np.stack([flux[:,i:j].mean(1) for i,j in [(1,5),(5,40),(40,200)]],1)
 peak=(onset>=np.roll(onset,1,0))&(onset>np.roll(onset,-1,0))&(onset>np.percentile(onset,78,axis=0))
 rows=[];bl=60/x['bpm'];t0=np.arange(len(z))*h/s
 for t,u,*_ in x['sections']:
  ids=(t0>=t)&(t0<u)
  if not ids.any():ids[np.argmin(abs(t0-t))]=True
  y=onset[ids];p=peak[ids];b=(t0[ids]-t)/bl
  bins=np.minimum(3,((t0[ids]-t)*4/(u-t)).astype(int)).clip(0)
  counts=np.array([p[bins==i].sum(0) for i in range(4)])/max(1,(u-t)/bl/4)
  rate=[np.abs(np.exp(2j*np.pi*k*b)@y)/(y.sum(0)+1e-6) for k in [.5,1,2,4]]
  rows.append(np.r_[counts.mean(0),counts[-1]-counts[0],counts[-2]-counts[0],counts.std(0),np.ravel(rate),y.mean(0),y.max(0)])
 a=np.array(rows);return np.c_[a,a[np.minimum(np.arange(len(a))+1,len(a)-1)]-a]
K='intro outro groove build drop breakdown break verse chorus'.split()
def features(x,a,b):
 l=np.array([K.index(t[2]) for t in x['sections']])
 m=np.eye(9)[l]
 prev=np.vstack([np.zeros(9),m[:-1]])
 nxt=np.vstack([m[1:],np.zeros(9)])
 more=np.vstack([m,np.zeros((3,9))])
 return np.c_[a,b,m,prev,nxt,more[2:len(m)+2],more[3:len(m)+3],a[:,30]>=72]

def predict(x,model):
 score=np.zeros((len(x),9))
 for tree,val in zip(model['trees'],model['values']):
  path=(x[:,tree[:,0].astype(int)]>tree[:,1])@np.array([1,2,4,8])
  score+=val[path]
 return score
def context(a):
 n=len(a);i=np.arange(n)
 y=a[:,30];low=a[:,32];l=a[:,35]
 f=np.minimum(i+1,n-1)
 r=np.minimum(f+((l[f]<=5)&(y[f]<55)),n-1)
 p=np.maximum(i-1,0)
 r2=np.minimum(r+1,n-1)
 v=a[:,[0,1,3,4,6,7,9,10,18,19,22,24,27,28,30,31,32,33,35,36,195,196,197,198,199,200,207,210,213,216]]
 dist=((v[:,None,:8]-v[None,:,:8])**2).mean(2)
 dist[abs(i[:,None]-i[None,:])<2]=1e5
 other=dist.argmin(1)
 return np.c_[v,v[r],v[p,:20],v[r]-v,v-v[p],v[other,:8],dist.min(1),y[other],y[r2],low[r2],low[r]-low,y[r]-y,y-y.max(),y[r]-y.max(),y[r2]-y.max(),(y[:,None]>=y[None,:]).mean(1),a[:,255+9:255+36]]
def gate(L,X,s,u):
 a=u.argmax(1);b=s.argmax(1);z=s[np.arange(len(L)),L]
 y=X[:,30];prev=X[:,69];nxt=X[:,108]
 rise=(nxt>=72)&(nxt>y+8)
 decisions=[
 (L==3)&(a==2),
 (L==3)&(a==5)&(X[:,32]<20)&(nxt<72),
 (L==4)&(a==3)&((y<72)|rise),
 (L==4)&(a==2)&(b==2),
 (L==2)&(a==4)&(y>=72)&((nxt>=72)|(prev>=72)),
 (L==2)&(a==3)&rise]
 protect=(L==3)&((X[:,113]<=4.25)|((X[:,276]>0)&(X[:,33]>0)))
 return np.where(~protect&(z<.8)&np.logical_or.reduce(decisions),a,L)
def protect_marks(x,p):
 p=p.copy()
 for j,(t,u,k,*_) in enumerate(x['sections']):
  if any(t<m['start']+(m['beats']+32)*60/x['bpm']-.02 and u>m['start']+.02 for m in x['marks']):
   p[j]=K.index(k)
 return p

def score13(X,L):
 V=context(X);s=np.zeros((len(L),9))
 for k in (2,3,4):
  with np.load(root/f'head{k}.npz') as m:s[L==k]=predict(V[L==k],m)
 with np.load(root/'ind.npz') as m:u=predict(X[:,m['cols']],m)
 return gate(L,X,s,u)
def classify(x,y,sr):
 y=np.asarray(y,dtype=np.float32)
 if y.ndim==2:y=y.mean(1)
 if len(x['sections'])<3 or len(y)/sr>1200:raise ValueError('仅用于分段完整的单曲，最长20分钟')
 x=dict(x,localStats=stats13(y,sr,x['sections']))
 X=features(x,extract(x,y,sr),drum(x,y,sr))
 if not np.isfinite(X).all():raise ValueError('音频特征异常')
 L=np.array([K.index(t[2]) for t in x['sections']])
 return [K[j] for j in protect_marks(x,score13(X,L))]
