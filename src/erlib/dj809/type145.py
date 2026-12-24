import numpy as np
classes=np.array('intro verse chorus build groove break breakdown drop outro'.split())
def desc(e,x,b,rows):
 t,u=np.array([r[:2] for r in rows]).T
 step=np.median(np.diff(e))
 d=e[-1]
 z=np.c_[x[:,:29],b]
 def avg(l,r,a=z):
  w=np.maximum(0,np.minimum(r[:,None],e[1:])-np.maximum(l[:,None],e[:-1]))
  w[w.sum(1)==0]=(abs((l+r)[w.sum(1)==0,None]/2-e[:-1]).argmin(1)[:,None]==np.arange(len(a)))
  return w@a/w.sum(1)[:,None]
 m=(t+u)/2
 a=avg(t,u)
 rank=(a[:,None]>z[None,:]).mean(1)
 sel=[0,1,3,5,6,8,9,15,17,18,24,26,27,29,33,37,39,40,41]
 f=a[:,sel]
 diff=avg(m,u)-avg(t,m)
 left=avg(t-4*step,t)[:,sel]
 right=avg(u,u+4*step)[:,sel]
 left2=avg(t-10*step,t)[:,sel]
 right2=avg(u,u+10*step)[:,sel]
 pos=np.c_[t/d,u/d,t,u,d-t,d-u,t<.1,u>d-.1,(u-t)/step,(u-t),m/d,np.log1p(t),np.log1p(np.maximum(0,d-u)),np.full(len(t),step)]
 dst=np.mean(((f[:,None]-f[None,:])/(f.std(0)+.05))**2,axis=2)
 dst+=100*(abs(m[:,None]-m[None,:])<25)
 repeat=np.c_[np.min(dst,1),np.sum(dst<.6,axis=1),np.min(dst+100*(m[:,None]<m[None,:]),axis=1),np.min(dst+100*(m[:,None]>m[None,:]),axis=1)]
 return np.c_[pos,a,rank,diff[:,sel],f-left,f-right,f-left2,f-right2,left,right,repeat]
def trans(y):
 ct=np.full((9,9),.6)
 for yy in y:np.add.at(ct,(yy[:-1],yy[1:]),1)
 return np.log(ct/ct.sum(1,keepdims=True))
def ridge(X,Y):
 mu=X.mean(0)
 sd=X.std(0)+1e-4
 A=np.clip((X-mu)/sd,-3,3)
 B=np.exp(-np.maximum(0,((A*A).sum(1)[:,None]+(A*A).sum(1)[None,:]-2*A@A.T))/X.shape[1])
 return dict(t145basis=A,t145mean=mu,t145std=sd,t145coef=np.linalg.solve(B+.45*np.eye(len(B)),Y))
def song(e,x,b):
 # Background rhythm priority vs midrange harmonic sustain.
 z=x[:,3:6]
 return np.r_[np.log(len(x)),np.log(e[-1]),np.mean(z[:,2]-z[:,0]),np.mean(z[:,2]-z[:,1]),
     np.percentile(z[:,2],20),np.median(x[:,14]-x[:,12]),np.median(x[:,23]-x[:,21])]
def fit(records):
 X=np.vstack([desc(e,x,b,ref) for key,e,x,b,ref in records])
 yy=[(np.array([r[2] for r in ref])[:,None]==classes).argmax(1) for *_,ref in records]
 Y=np.eye(9)[np.concatenate(yy)]
 m=ridge(X,Y)
 m.update(t145trans=trans(yy),t145y=Y)
 f=np.vstack([song(e,x,b) for key,e,x,b,ref in records])
 target=np.array([min(1,sum((u-t) for t,u,k,v in ref if k in ('verse','chorus'))/e[-1]*3) for key,e,x,b,ref in records])
 m.update(t145song=f,t145vocal=target)
 return m
def scores(m,e,x,b,rows):
 f=desc(e,x,b,rows)
 z=np.clip((f-m['t145mean'])/m['t145std'],-3,3)
 a=m['t145basis']
 delta=np.maximum(0,((z*z).sum(1)[:,None]+(a*a).sum(1)[None,:]-2*z@a.T))/a.shape[1]
 p=np.exp(-delta)@m['t145coef']
 nn=np.exp(-delta*7)
 f=m['t145song'];f=f-song(e,x,b)
 k=np.exp(-np.square(f/(f.std(0)+.0001)).mean(1)*2)
 vocal=np.dot(k,m['t145vocal'])/max(k.sum(),1e-7)
 track=song(e,x,b)
 vocal*=np.clip(.5+.8*(track[1]-np.log(260))+.45*(track[2]+track[3])/2,.1,1.7)
 return min(vocal,.42),p,nn@m['t145y']/np.maximum(nn.sum(1,keepdims=True),1e-9),m['t145trans']
def decode(rows,s,w=.25,q=0.,v=.12,r=1.05):
 vocal,p,nn,tr=s
 y=np.array([u[2] for u in rows])[:,None]==classes
 score=p*(1-q)+q*nn+w*y
 score[:,1:3]+=r*vocal*np.clip((np.array([[u-t] for t,u,*_ in rows]))/5,0,1)
 score[:,2]+=vocal*(y[:,7]*.22-y[:,3]*.2)
 score[:,1]+=vocal*(y[:,3]*.22-y[:,7]*.25)
 score[0,0]+=.8
 score[-1,-1]+=.45
 a=score[0]
 trace=[]
 for b in score[1:]:
  nxt=a[:,None]+tr*v
  trace.append(nxt.argmax(0))
  a=nxt.max(0)+b
 best=[a.argmax()]
 for t in trace[::-1]:best.append(t[best[-1]])
 return [[l,u,str(classes[k]),v] for (l,u,_,v),k in zip(rows,best[::-1])]
def predict(m,e,x,b,rows):
 return decode(rows,scores(m,e,x,b,rows))

