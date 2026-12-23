import numpy as np
keys='intro verse chorus groove build break breakdown drop outro'.split()
def context785(z,f):
 f=np.array(f);lab=np.array([[k==c for c in keys] for _,_,k,_ in z],float)
 a=np.c_[lab,[y for t,u,k,y in z],f[:,[4,8,10,11,15,19,23,-3,-2,-1]]]
 l=np.vstack((a[:1],a[:-1]));r=np.vstack((a[1:],a[-1:]))
 return np.c_[a,f,l,r,a-l,r-a]
def design785(X,m):
 h=np.clip((X-m['mean'])/m['std'],-3,3)
 return np.c_[np.ones(len(X)),h,np.tanh(h@m['W'])]
def fit785(X,Y,reg):
 m=dict(mean=X.mean(0),std=X.std(0).clip(.05),W=np.random.default_rng(785).normal(size=(X.shape[1],300))/np.sqrt(X.shape[1]))
 a=design785(X,m)
 g=np.eye(a.shape[1])*reg;g[0,0]=0
 m['beta']=np.linalg.solve(a.T@a+g,a.T@Y)
 return m
def correct785(z,f,m):
 h=design785(context785(z,f),m)@m['beta']
 out=[]
 for (t,u,k,y),s in zip(z,h):
  p=keys[np.argmax(s[:-1])]
  if k in ('groove','chorus','build','verse','breakdown') and p in ('groove','chorus','build','verse' ,'breakdown') and s[keys.index(p)]-s[keys.index(k)]>float(m['margin']) and u-t>=4:
   if p!='drop' or (y>=78 and s[-1]>=78):k=p
  if k not in ('intro','outro','break') and u-t>=3 and float(m['weight'])>0:
   y=round(float(np.clip(y+float(m['weight'])*np.clip(s[-1]-y,-12,12),72 if y>=72 else 0,100 if y>=72 else 71.99)),2)
  out.append([t,u,k,y])
 return out
