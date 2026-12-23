import numpy as np
def context(z,f):
 f=np.asarray(f)
 y=np.array([a[-1] for a in z])
 k=np.array([a[2] for a in z])
 lab=np.stack([k==t for t in 'drop groove build break breakdown intro outro verse chorus'.split()],1)
 a=np.c_[f[:,[4,8,10,11,12,13,15,17,19,21,23,27,28,29,31,32,34,35,36,38,41,42,43,44,45,48,49,50,-6,-5,-4,-1]],y]
 pos=f[:,[-3,-2]]
 b=np.c_[a[:,[0,1,3,4,6,10,-1]],lab]
 ix=np.arange(len(z))
 def at(n):return b[np.clip(ix+n,0,len(z)-1)]
 dist=np.mean(((a[:,None,:11]-a[None,:,:11])/a[:,:11].std(0).clip(.1))**2,axis=2)
 nearest=np.argmin(dist+np.eye(len(z))*100,axis=1)
 ranks=np.mean(a[:,None,:11]>a[None,:,:11],1)
 return np.c_[a,pos,lab,ranks,a[:,:11]-np.percentile(a[:,:11],85,axis=0),b[nearest],at(-1),at(1),b[:,:7]-at(-1)[:,:7],b[:,:7]-at(1)[:,:7]]
def estimate72(z,f,m):
 h=np.clip((context(z,f)-m['mu'])/m['sd'],-3,3)
 return np.c_[np.ones(len(z)),h,np.tanh(h@m['W'])]@m['coef']
def adjust(k,y,s):
 if k not in ('drop','groove') or y<35:return y
 weight=.35 if k=='drop' else .6
 delta=float(np.clip(weight*(s-y),-5,5))
 if abs(delta)<1:return y
 return round(float(np.clip(y+delta,72 if y>=72 else 35,100 if y>=72 else 71.99)),2)
def apply(z,f,m):
 scores=estimate72(z,f,m)
 return [[t,u,k,adjust(k,y,s[-1]) if u-t>=5 else y] for (t,u,k,y),s in zip(z,scores)]
