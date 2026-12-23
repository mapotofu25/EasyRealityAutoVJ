import numpy as np
from pathlib import Path
def features(e,x,b,rows):
 f=np.c_[b,x[:,:9],x[:,18:20],x[:,27:29]]
 f=np.nan_to_num(f.astype(float))
 step=np.median(np.diff(e))
 def mean(t,u):
  w=np.maximum(0,np.minimum(u,e[1:])-np.maximum(t,e[:-1]))
  return np.average(f,axis=0,weights=w) if w.sum()>0 else f[0 if t<=0 else -1]
 data=[]
 for t,u,k,v in rows:
  z=mean(t,u)
  head=mean(t,min(t+step*2,u))
  tail=mean(max(t,u-step*2),u)
  sub=[4,8,10,11,15,19,23]
  idx=np.flatnonzero((e[:-1]<(t+u)*.5+(u-t)*.4)&(e[1:]>t+.1*(u-t)))
  if not len(idx):idx=[np.argmin(abs(e[:-1]-t))]
  data.append(np.r_[z,head[sub]-mean(t-step*2,t)[sub],tail[sub]-head[sub],np.std(f[idx][:,sub],axis=0),np.min(f[idx][:,[4,8,23]],axis=0),t/e[-1],u/e[-1],min(16,(u-t)/step)])
 return np.array(data)
def design(f,m):
 z=np.clip((f-m['mu'])/m['sd'],-3,3)
 return np.c_[np.ones(len(z)),z,np.maximum(0,z@m['W'])]
def fit(f,y):
 m=dict(mu=f.mean(0),sd=f.std(0).clip(.01),W=np.random.default_rng(625).normal(size=(f.shape[1],160))/np.sqrt(f.shape[1]))
 a=design(f,m)
 reg=np.eye(a.shape[1])*40;reg[0,0]=0
 m['coef']=np.linalg.solve(a.T@a+reg,a.T@y)
 return m
def scores(f,m):
 return design(f,m)@m['coef']
def apply(rows,f,m):
 out=[]
 continuation=False
 for (t,u,k,v),z,(energy,drop) in zip(rows,f,scores(f,m)):
  y=v
  rise=z[28]>6 and z[29]>.25
  release=(rise or continuation) and z[11]>1.1 and z[4]>-7 and drop>.8 and energy>=78
  if u-t>=4:
   if k=='drop' and drop>.58 and energy>v and z[4]>-9 and z[11]>.65:
    y=max(v,min(v+15,.3*v+.7*energy))
    if v<72<=y and (drop<.77 or z[11]<1 or z[8]<.35):y=71
   elif k=='drop' and drop<.23 and energy<v-12 and z[8]<.35:
    y=max(v-14,.45*v+.55*energy)
   elif k=='groove' and release and v>=65 and t>rows[-1][1]/8:
    k='drop';y=max(v,min(v+15,energy))
  if v<72<=y and (u-t<8 or z[-6]<-14 or z[-5]<.10):
   k,y=rows[len(out)][2],v
  continuation=k=='drop' and release
  out.append([t,u,k,v if y==v else round(float(np.clip(y,0,100)),2)])
 return out
