import numpy as np
def pairs(z,f):
 for j,(t,u,k,y) in enumerate(z[:-2]):
  if k not in ('drop','groove') or z[j+1][2]!='build' or z[j+2][2]!='drop' or u-t<6:continue
  a,b=f[j],f[j+2];v=z[j+2][-1]
  yield j,np.r_[a[11],b[11],a[11]/max(b[11],.1),a[8],b[8],a[4]-b[4],min(0,y-v),a[11]-b[11]]

def pred(x,m):
 return np.r_[1,np.clip((x-m['mu'])/m['sd'],-3,3)]@m['coef']

def correct(rows,f,m):
 strength=estimate(f,m)
 out=[list(a) for a in rows]
 for j,x in pairs(rows,f):
  t,u,k,y=rows[j]
  if k!='drop' or x[0]>=.85 or x[2]>=.7 or x[3]<.70 or x[6]>=-3:continue
  if rows[j+2][3]<80 or (j and rows[j-1][2]=='drop'):continue
  score,energy=pred(x,m)
  if score>=.60 and strength[j]<.65:
   out[j]=[t,u,'groove',round(float(np.clip(energy,max(y-12,0),y)),2)]
 return out

def acoustics(f):
 f=np.asarray(f)
 a=f[:,[4,8,10,11,12,13,15,17,19,21,23,26,27,28,29,31,32,34,35,36,38,41,42,43,44,45,48,49,50,-6,-5,-4,-1]]
 before=np.vstack((a[:1],a[:-1]))
 after=np.vstack((a[1:],a[-1:]))
 ix=[0,1,2,3,6,10]
 return np.c_[a,before[:,ix],after[:,ix],(a-np.percentile(a,85,axis=0))[:,ix],(a-before)[:,ix],(a-after)[:,ix]]
def estimate(f,m):
 x=np.clip((acoustics(f)-m['center'])/m['scale'],-3,3)
 return np.c_[np.ones(len(x)),x,np.tanh(x@m['proj'])]@m['beta']
