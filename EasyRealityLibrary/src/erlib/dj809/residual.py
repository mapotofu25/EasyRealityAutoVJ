import numpy as np
labels="intro groove verse chorus breakdown build break drop outro".split()
def inputs(z,f):
 v=np.array([a[3] for a in z])
 return np.c_[v,v**2/100,np.array([[float(k==h) for h in labels] for t,u,k,y in z]),f[:,:28]]
def calibrate(z,f,m):
 x=inputs(z,f)
 pred=m['bias']+np.clip((x-m['center'])/m['scale'],-3,3)@m['beta']
 result=[]
 for (t,u,k,y),delta in zip(z,pred):
  if u-t>=3 and k not in ('intro','break','outro'):
   y=round(float(np.clip(y+np.clip(delta,-8,8),72 if y>=72 else 0,100 if y>=72 else 71.99)),2)
  result.append([t,u,k,y])
 return result
