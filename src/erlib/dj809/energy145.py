import numpy as np
def features(e,x,b,rows):
 mid=(e[1:]+e[:-1])/2
 z=np.c_[x[:,:9],x[:,9:12],x[:,18:20],b[:,[0,2,4,5,8,10,11,13]],b[:,4]-b[:,0],b[:,4]-b[:,5]]
 z=np.clip(z,-40,25)
 z=np.c_[z,z-np.percentile(z,80,axis=0)]
 rr=[]
 for t,u,k,v in rows:
  w=np.maximum(0,np.minimum(e[1:],u)-np.maximum(e[:-1],t))
  if w.sum()==0:w[np.argmin(abs(mid-t))]=1
  a=w@z/w.sum()
  rel=z[w>0]
  rr.append(np.r_[a,rel.std(0)[:24],a[:24]-np.median(z[:,:24],0),
   min(1,t/24),min(1,(e[-1]-u)/24),np.log1p(u-t),np.median(np.diff(e)),
   [k==h for h in ['break','breakdown','intro','outro','build','groove','drop','chorus','verse']]])
 return np.array(rr)
def fit(records):
 valid=[(e,x,b,rows) for _,e,x,b,rows in records if rows[0][3]!=None]
 a=np.vstack([features(e,x,b,r) for e,x,b,r in valid])
 y=np.array([v for *_,r in valid for t,u,k,v in r])
 mu=a.mean(0);sd=np.maximum(a.std(0),.001)
 z=np.clip((a-mu)/sd,-3,3)
 m=dict(ez=z,emu=mu,esd=sd)
 for i,ids in enumerate(spaces()):
  a=z[:,ids]
  for j,g in enumerate([.4,1.2]):
   target=np.c_[y-50,(y>=85)-.3,(y<60)-.4]
   m[f'en145_{i}_{j}']=np.linalg.solve(kernel(a,a,g)+np.eye(len(a))*.3,target)
 return m
def spaces():
 return [np.r_[0:24,96:100],np.r_[0:48,96:109],np.r_[0:109],np.r_[0:24,96:109],np.r_[0:100]]
def kernel(a,b,g):
 k=a@b.T/a.shape[1]
 return .3*k+np.exp(g*(2*k-(a*a).mean(1)[:,None]-(b*b).mean(1)))
def predict(m,e,x,b,rows):
 if not rows:return []
 z=np.clip((features(e,x,b,rows)-m['emu'])/m['esd'],-3,3)
 out=[]
 for i,ids in enumerate(spaces()):
  for j,g in enumerate([.4,1.2]):
   out.append(kernel(z[:,ids],m['ez'][:,ids],g)@m[f'en145_{i}_{j}']+[50,.3,.4])
 Y=np.array(out)
 neutral=Y[[0,1,8,9]].mean(0)
 typed=Y[2:8].mean(0)
 values=calibrate(np.array([float(r[3]) for r in rows]),np.array([r[2] for r in rows]),neutral,typed,np.array([u-t for t,u,*_ in rows]))
 base=np.array([r[3] for r in rows])
 d=np.array([u-t for t,u,*_ in rows])
 if not flat(base,d):
  return [[t,u,k,round(float(np.clip(v,0,100)),2)] for (t,u,k,_),v in zip(rows,values)]
 result=[]
 step=np.median(np.diff(e))
 for (t,u,k,raw),v in zip(rows,values):
  end=u
  if (k=='outro' and u==e[-1]) or (k=='drop' and u<e[-1] and x[np.searchsorted(e,u),0]<-18):
   tail=np.searchsorted(e,u)
   while tail and b[tail-1,11]<.6:tail-=1
   if tail and b[tail-1,11]<.75:tail-=1
   while tail<np.searchsorted(e,u) and b[tail,11]>.4:tail+=1
   if u-e[tail]>=.95*step and e[tail]-t>=4*step:end=float(e[tail])
  w=np.maximum(0,np.minimum(e[1:],end)-np.maximum(e[:-1],t))
  bass,pulse,lo,kick,mid=np.average(np.c_[b[:,8],b[:,11],x[:,0],x[:,1],x[:,3]],weights=w,axis=0)
  if raw>70 and v>=55 and k in ('drop','groove','chorus','outro'):
   support=np.clip((bass-.42)/.28,0,1)*np.clip((pulse-.44)/.4,0,1)
   dominance=np.clip((kick-mid+.1)/2.5,0,1)
   if lo>-15 and end-t>=4*step:
    v=raw-10+support*(3+13*dominance)
    if k=='outro':v=min(v,79)
    if dominance<.6:v=min(v,70+.9*dominance)
    if k=='drop' and dominance>.6 and support>.7:v+=2
  result.append([t,end,k,round(float(np.clip(v,0,100)),2)])
  if end<u:result.append([end,u,'outro' if u==e[-1] else 'break',10.])
 return result
def flat(base,d):
 return np.sum(d[base>=72])/np.sum(d)>.5 and np.percentile(base,95)<82
def calibrate(base,h,a,z,d):
 v=base.copy()
 ambience=h=='outro'
 plateau=flat(base,d)

 good=(a[:,1]>.56)&(z[:,1]>.63)&(base>72)&(base<88)&(h=='drop')
 if not plateau:v=np.where(good,base+.74*np.maximum(0,z[:,0]-base)+2,v)
 weak=(a[:,0]<68)&(z[:,0]<68)&ambience
 v=np.where(weak,np.minimum(v,z[:,0]+4),v)
 v=np.where((a[:,2]>.47)&(z[:,0]<80)&(base>72)&(base<85),np.minimum(v,68),v)
 v=np.where((h=='build')&(z[:,1]<.25),np.minimum(v,69),v)
 v=np.where((h=='drop')&(a[:,1]<.2)&(z[:,1]<.5),np.minimum(v,69),v)
 v=np.where((base>65)&(a[:,0]<55)&(z[:,1]<.5),np.minimum(v,.35*base+.65*a[:,0]),v)
 core=(base>67)&(base<72)&(h=='groove')&(a[:,0]>65)&(z[:,0]>61)&(a[:,1]>.2)&(a[:,2]<.35)
 v=np.where(core,74.,v)
 return v


