from pathlib import Path
import json,sys,csv,numpy as np
from . import model,infer
root=Path(__file__).resolve().parent
classes=np.array('intro verse chorus build groove break breakdown drop outro'.split())
def context(x,b):
 a=np.c_[x[:,:9],x[:,18:27],b[:,[0,4,8,10,11]]]
 avg=lambda l,h:np.mean([a[np.clip(np.arange(len(a))+i,0,len(a)-1)] for i in range(l,h)],axis=0)
 left,right=avg(-4,0),avg(0,4)
 return np.c_[x,b,left,right,right-left,abs(right-left)]
def describe(e,x,b,segments):
 mid=(e[:-1]+e[1:])/2
 z=np.c_[x[:,:29],b]
 rows=[]
 for t,u,*_ in segments:
  def avg(l,r):
   w=np.maximum(0,np.minimum(r,e[1:])-np.maximum(l,e[:-1]))
   if w.sum()<1e-6:return z[np.argmin(abs(mid-(l+r)/2))]
   return np.average(z,axis=0,weights=w)
  a=avg(t,u)
  step=np.median(np.diff(e))
  m=(u+t)/2
  rows.append(np.r_[a,avg(m,u)-avg(t,m),a-avg(t-3*step,t),avg(u,u+3*step)-a,
   t/e[-1],(e[-1]-u)/e[-1],t==0,abs(e[-1]-u)<.1,np.log1p((u-t)/step),min(t/40,1),min((e[-1]-u)/40,1)])
 return np.array(rows)
def segment_fit(records):
 v=np.vstack([describe(e,x,b,ref) for _,e,x,b,ref in records])
 y=np.array([r[2] for *_,ref in records for r in ref])[:,None]==classes
 mu=v.mean(0);sd=v.std(0)+1e-4
 a=np.clip((v-mu)/sd,-3,3)
 w=np.sqrt(.1/np.maximum(y.mean(0),.02))
 return dict(sx=a,sy=y*w,sm=mu,ss=sd)
def segment_scores(m,e,x,b,rows):
 a=np.clip((describe(e,x,b,rows)-m['sm'])/m['ss'],-3,3)
 delta=((a[:,None,:]-m['sx'])**2).mean(2)
 kernel=np.exp(-delta*5)
 return (kernel@m['sy'])/np.maximum(kernel.sum(1)[:,None],1e-8)

def fit(records):
 a=np.vstack([context(x,b) for _,e,x,b,ref in records])
 ys=[]
 for _,e,x,b,ref in records:
  _,ty,bd=model.prepare(ref,e)
  ys.append(np.c_[ty[:,None]==classes,bd])
 y=np.vstack(ys)
 m=dict(mean=a.mean(0),std=a.std(0)+1e-5,proj=np.random.default_rng(104).normal(size=(a.shape[1],384))/np.sqrt(a.shape[1]),classes=classes)
 h=model.basis(a,m)
 w=(y[:,:-1]@np.clip((.11/y[:,:-1].mean(0).clip(.01))**.5,.6,2.5))[:,None]
 reg=np.eye(h.shape[1])*90
 reg[0,0]=0
 m['coef']=np.linalg.solve(h.T@(w*h)+reg,h.T@(w*y))
 # Fit an independent energy head on tracks with DJ scores only.
 valid=np.concatenate([np.full(len(x),ref[0][3] is not None) for _,e,x,b,ref in records])
 targets=np.concatenate([model.prepare(ref,e)[0] for _,e,x,b,ref in records if ref[0][3] is not None])
 he=h[valid]
 m['dj']=np.linalg.solve(he.T@he+reg*2,he.T@targets)
 # Refit the bass model within each fold, including the original reference library.
 low=np.vstack([infer.inputs(x,b) for _,e,x,b,ref in records])[valid]
 mu=low.mean(0);sd=np.maximum(.001,low.std(0))
 rand=np.random.default_rng(68).normal(size=(low.shape[1],180))/np.sqrt(low.shape[1])
 q=infer.basis(dict(mu=mu,sd=sd,rand=rand),low)
 reg=np.eye(q.shape[1])*45;reg[0,0]=0
 w=np.where(targets>=85,5,np.where(targets<60,2,1.))
 m.update(mu=mu,sd=sd,rand=rand,energy=np.linalg.solve(q.T@(w[:,None]*q)+reg,q.T@(w*targets)),high=np.linalg.solve(q.T@q+reg,q.T@(targets>=85)))
 m.update(segment_fit(records))
 m.update(type145.fit(records))
 m.update(energy145.fit(records))
 return m
def calibrate(rows,e,x,b,learned):
 step=np.median(np.diff(e))
 mid=(e[1:]+e[:-1])/2
 peak,cover,attack,pulse=b[:,4],b[:,8],b[:,10],b[:,11]
 def measure(t,u):
  ix=(mid>=t)&(mid<u)
  if not ix.any():ix[np.argmin(abs(mid-(t+u)/2))]=True
  return np.mean(np.c_[peak,cover,attack,pulse,x[:,0],x[:,8],learned][ix],0)
 # A one-bar bass gap followed by a full kick pattern may lie inside a long section.
 out=[]
 fast=step<1.31
 for idx,(t,u,k,v) in enumerate(rows):
  original_end=u
  p,c,a,h,lo,db,ml=measure(t,u)
  if fast and idx+1<len(rows) and rows[idx+1][2] not in ('outro','break','breakdown') and u-t>step*3 and k in ('drop','build','groove'):
   for j in np.where((e[:-1]>t+step*2)&(e[:-1]<u+.01)&(e[:-1]>=u-step*2.1))[0]:
    if j+2>=len(b):continue
    if attack[j]<1 and x[j,27]<-7 and x[j,0]<-19 and cover[j]<.27 and x[j,0]<x[j-1,0]-6 and cover[j+1]>.55 and peak[j+1]>-6 and abs(e[j+1]-u)<.1:
     if x[j-1,6]<-8 and attack[j-1]<1.5 and x[j-1,8]<-3:j-=1
     u=float(e[j]);p,c,a,h,lo,db,ml=measure(t,u)
     break
  if fast:
   v=.72*v+.28*ml
   sustained=h<.31 and a<.95
   if k=='build' and p<-17 and c<.06 and a<.6 and u-t>step*2:
    k='breakdown'
   if k=='build' and u-t<=step*2.1 and lo<-19 and c<.16:k='break'
   if k=='drop' and sustained and db<-2.5:k='build'
   if k=='chorus' and h>1.4 and a>2.4 and p>-5:k='drop'
   if k=='outro' and u<e[-1] and (not out or out[-1][2]!='drop' or h<1.4) and db>-2.5 and p>-3 and h>.48 and a>1.2:k='drop'
   if k=='outro' and sustained and u<e[-1] and db>-5:k='build'
   if k=='intro' and sustained:v=min(v,19+12*h+5*a)
   if k=='break':v=min(v,13+6*c)
   if k=='breakdown':v=min(v,12+12*h+6*c)
   if k=='drop' and p>-5.5 and db>-3.9 and a>1.15 and h>.45:
    v=max(v,min(98,84+6*h+2*a))
   if c>.67 and p>-5 and db>-2.6 and a>1 and k in ('build','drop'):
    k='drop';v=max(v,86+min(8,a*3))
   if k=='build' and h<.65 and lo<-10 and c<.7:v=min(v,35+22*h)
   if k=='build' and sustained:
    v=min(v,52+20*h)
    if out and out[-1][2]=='drop' and a<.8:
     k='breakdown';v=min(v,18+15*h)
   if k=='outro' and db<-25:v=min(v,7)
   if c<.1 and p<-10:v=min(v,12+4*a+2*h+max(0,db+10)*2)
  else:
   v=.55*v+.45*ml
   if k in ('break','intro','outro') and db<-12 and p<-12:v=min(v,24)
  out.append([t,u,k,round(float(np.clip(v,0,100)),2)])
  if u<original_end:out.append([u,original_end,'break',round(10+12*float(attack[j]),2)])
 return out

def refine(rows,step):
 out=[]
 for t,u,k,v in rows:
  if out:
   a,_,last,w=out[-1]
   opening=(last=='intro' and t<step*40 and k in ('intro','breakdown') and max(v,w)<23)
   same=last==k and k=='intro' and a==0 and abs(w-v)<20 and t<8*step
   tiny=(a==0 and t<step*1.8 and k!='drop')
   if opening or same or tiny or (u-t<step and u==rows[-1][1] and k==last):
    out[-1]=[a,u,last if not tiny or k=='breakdown' else k,(w*(t-a)+v*(u-t))/(u-a)]
    continue
  out.append([t,u,k,v])
 return [[a,b,k,round(v,2)] for a,b,k,v in out]

def plateau(rows,e,x,b):
 # Consecutive high scores can hide a one-bar pause and a new phrase.
 step=np.median(np.diff(e))
 count=sum((u-t) for t,u,k,v in rows if k=='drop')
 from itertools import groupby
 longest=max((sum(u-t for t,u,k,v in run) for isdrop,run in groupby(rows,key=lambda row:row[2]=='drop') if isdrop),default=0)
 if count<.54*e[-1] or step<1.31 or longest<step*48:return rows
 out=[]
 for t,u,k,v in rows:
  inside=(e[:-1]>=t-.02)&(e[:-1]<u-.02)
  gap=np.where(inside & (b[:,4]<-22) & (x[:,0]<-26))[0]
  if k=='intro' and t==0 and len(gap)>=3 and e[gap[-1]+1]<u-2*step:
   end=e[gap[-1]+1]
   out.append([0,float(end),'intro',min(20,v)])
   t=float(end);k='build'
  if k=='drop' and len(gap) and e[gap[0]]>t+step and abs(e[gap[0]+1]-u)<.03:
   out.append([t,float(e[gap[0]]),k,min(v,74)])
   t=float(e[gap[0]]);k='break';v=14
  if k=='break' and len(gap) and u-t>1.6*step:
   v=min(v,32)
  if k=='drop':
   v=.65*v+.35*min(62+max(0,float(np.mean(b[inside,11]))-.8)*9,v) if inside.any() else v
   if out and out[-1][2]=='break' and len(gap):k='chorus'
  out.append([t,u,k,round(float(v),2)])
 return out

from . import boundary145,energy145,type145,layer
def align32(rows,beat):
 # Only repair complementary one-beat offsets. Preserve both outer boundaries.
 out=[list(row) for row in rows]
 for left,right in zip(out,out[1:]):
  a=(left[1]-left[0])/beat
  b=(right[1]-right[0])/beat
  if abs(left[1]-right[0])>1e-6 or abs(a+b-64)>.02:continue
  if abs(abs(a-32)-1)<.02 and abs(abs(b-32)-1)<.02:
   left[1]=right[0]=(left[0]+right[1])/2
 return out

def repeated_builds(rows,e,x,b):
 # Repeated 64-beat tension phrases leading to a sustained kick return.
 if len(rows)<6:return rows
 step=float(np.median(np.diff(e)))
 a=[]
 for t,u,k,v in rows:
  w=np.maximum(0,np.minimum(e[1:],u)-np.maximum(e[:-1],t))
  a.append(np.average(np.c_[x[:,:9],b[:,8]],weights=w,axis=0))
 a=np.asarray(a)
 candidates=[]
 for i in range(2,len(rows)-1):
  if not all(k in ('drop','groove','build') and abs((u-t)/step-8)<.1 for t,u,k,v in rows[i-2:i]):continue
  if rows[i][2]!='drop' or rows[i][3]<80:continue
  lead=a[i-2:i];hit=a[i:i+2]
  if hit[:,1].mean()-lead[:,1].mean()<4 or hit[:,9].mean()<.65:continue
  if a[i,8]-lead[-1,8]<1 or lead[-1,0]>lead[0,0]-3:continue
  candidates.append(i)
 out=[list(r) for r in rows]
 for i in candidates:
  if not any(abs(i-j)>3 and np.mean(abs(a[i-2:i,:9]-a[j-2:j,:9]))<1.2 for j in candidates):continue
  for offset in (4,3):
   j=i-offset
   if j<0 or rows[j][2]!='drop' or a[i,1]-a[j,1]<2 or abs((rows[j][1]-rows[j][0])/step-8)>.1:continue
   if offset==4 and rows[j+1][2]!='drop':continue
   out[j][2:]=['groove',round(min(rows[j][3],float(np.clip(76-2*(a[i,1]-a[j,1]),55,70))),2)]
  for j in (i-2,i-1):
   out[j][2:]=['build',round(min(rows[j][3],float(np.clip(77-1.6*(a[i,1]-a[j,1])+(2 if j==i-1 else -2),48,70))),2)]
 return out


def late_drop(rows, e, x, b):
 # A rising pulse ending in a four-beat bass cut can precede the actual drop.
 result = [list(r) for r in rows]
 step = float(np.median(np.diff(e)))
 for i in range(1,len(rows)-1):
  prev, lead, hit = rows[i-1:i+2]
  if (prev[2],lead[2],hit[2]) != ('build','drop','drop'):continue
  if any(abs((r[1]-r[0])/step-8)>.03 for r in [prev,lead]):continue
  if hit[1]-hit[0]<step*3.99:continue
  def frames(r):
   return np.flatnonzero((e[:-1]>=r[0]-.01)&(e[:-1]<r[1]-.01))
  a,c,h = map(frames,(prev,lead,hit))
  if len(a)!=8 or len(c)!=8 or len(h)<4:continue
  if b[a,11].mean()>.5 or b[c[4:7],11].mean()-b[c[:3],11].mean()<.35:continue
  if x[c[-1],0]>x[c[:-1],0].mean()-8 or b[c[-1],8]>.25:continue
  if x[h[:4],1].mean()-x[c[:-1],1].mean()<3.5 or b[h[:4],11].mean()<1:continue
  result[i-1][2]='groove'
  result[i][2:]=['build',min(lead[3],69.)]
 return result

def phrase_contrast(rows,e,x,b):
    """Compare the pulse of sustained bass with this track's own releases."""
    if len(rows)<4:
        return rows
    step=float(np.median(np.diff(e)))
    out=[list(row) for row in rows]
    pulse=b[:,11]
    coverage=b[:,8]
    stats=[]
    for t,u,k,v in rows:
        w=np.maximum(0,np.minimum(e[1:],u)-np.maximum(e[:-1],t))
        stats.append(np.average(np.c_[coverage,pulse,x[:,8],x[:,1],x[:,6]],axis=0,weights=w))
    anchors=[a[1] for a,(t,u,k,v) in zip(stats,rows)
             if k=='drop' and v>=78 and a[0]>.5 and u-t>=step*6]
    if not anchors or max(anchors)<.9:
        return rows
    limit=min(.30,max(anchors)*.32)
    for j,(t,u,k,v) in enumerate(rows):
        c,h,db,kick,top=stats[j]
        inside=(e[:-1]>=t-.01)&(e[:-1]<u-.01)
        if not inside.any() or pulse[inside].max()>.65 or x[inside,2].mean()<-10:
            continue
        if k!='drop' or kick < -12 or u-t<step*6 or h>=limit or c<.7 or v<60:
            continue
        cap=round(float(np.clip(56+24*h,56,66)),2)
        out[j][2:]=['groove',min(v,cap)]
    for j in range(1,len(rows)-1):
        t,u,k,v=rows[j]
        if k!='drop' or out[j-1][2]!='groove' or rows[j-1][2]!='drop':
            continue
        c,h,db,kick,top=stats[j]
        if .32<h<.60 and top>stats[j-1][4]+2 and stats[j+1][1]>2*h:
            out[j][2:]=['build',min(v,66.)]
    # A quiet bass bed followed by sustained bass is not yet a release.
    for j in range(1,len(rows)-1):
        if rows[j+1][2]!='drop' or rows[j][2]!='build' or rows[j-1][2]!='breakdown' or out[j+1][2]!='groove':
            continue
        if stats[j][0]>.65 and stats[j][1]<.25 and stats[j-1][0]>.7:
            for n in (j-1,j):
                if abs(rows[n][1]-rows[n][0]-step*8)<.03:
                    if n==j:out[n][2]='groove'
                    out[n][3]=round(float(max(rows[n][3],np.clip(54+2*stats[n][2],30,48))),2)
    # Delay a weak first release when the kick and sub strengthen a phrase later.
    for j in range(1,len(rows)-1):
        if out[j-1][2]!='build' or out[j][2]!='drop' or out[j+1][2]!='drop':
            continue
        if (out[j][3]<72 and out[j+1][3]>=85 and stats[j][0]<.6
                and stats[j+1][3]-stats[j][3]>2 and stats[j+1][2]-stats[j][2]>1):
            out[j][2]='groove'
    # Opening silence, steady bass and a short gap before the first change.
    if out[0][2]=='intro' and out[1][2] in ('build','groove'):
        end=out[1][1]
        j=int(np.argmin(abs(e-end)))
        start=np.flatnonzero(x[:,8]>-12)
        if len(start) and 1<=start[0]<=3 and j-start[0]>=9 and j<=21 and abs(e[j]-end)<.01:
            i=int(start[0])
            body=slice(i,j-1)
            if (x[:i,8].mean()<-22 and x[j-1,0]<-24 and coverage[j-1]<.15
                and coverage[body].mean()>.75 and pulse[body].mean()<.4):
                level=round(float(np.clip(60+x[body,8].mean(),44,63)),2)
                out[:2]=[[0.,float(e[i]),'intro',12.],[float(e[i]),float(e[j-1]),'groove',level],
                         [float(e[j-1]),end,'break',16.]]
    # The mix-out often recaps the opening drum loop with the lead removed.
    if len(out)>=7 and out[-1][2]=='outro':
        j=len(out)-1
        while j and out[j][2] in ('groove','outro'):j-=1
        if j>=3 and out[j][2]==out[j-1][2]=='drop' and out[j-2][2]=='build':
            t,u=out[j-1][0],out[j][1]
            if 15.9*step<u-t<16.1*step and step*12<e[-1]-u<step*26:
                main=(e[:-1]>=t-.01)&(e[:-1]<u-.01)
                tail=(e[:-1]>=u-.01)&(e[:-1]<u+step*8-.01)
                lead=(e[:-1]>=t-8*step-.01)&(e[:-1]<t-.01)
                if main.sum()==16 and tail.sum()==8 and lead.any():
                    def similarity(v):
                        return min(np.abs(x[n:n+8,:9]-v).mean() for n in range(17))
                    if (similarity(x[main,:9][:8])<1.8 and similarity(x[tail,:9])<1.4 and
                        x[main,4].mean()<x[lead,4].mean()-3 and x[tail,8].mean()<x[main,8].mean()-2):
                        out[j-2][2]='break'
                        for n in range(j-1,len(out)):
                            out[n][2]='outro'
                            out[n][3]=min(68.,out[n][3])
    return out

def adjacent_release(rows,e,x,b):
    # Compare four-beat windows against adjacent strong drops, allowing a short pickup.
    out=[list(a) for a in rows]
    step=float(np.median(np.diff(e)))
    for j,(t,u,k,v) in enumerate(rows):
        if k not in ('groove','drop') or v>=72 or abs((u-t)/step-8)>.03:
            continue
        inside=np.flatnonzero((e[:-1]>=t-.01)&(e[:-1]<u-.01))
        if len(inside)!=8:continue
        for neighbor in (j+1,j-1):
            if not 0<=neighbor<len(rows):continue
            l,h,typ,level=rows[neighbor]
            if typ!='drop' or level<82:continue
            anchor=np.flatnonzero((e[:-1]>=l-.01)&(e[:-1]<h-.01))
            if len(anchor)<6:continue
            # Similar low bands and transient strength, not merely a loud mix.
            vec=np.c_[x[:,0:2],x[:,8],b[:,4],b[:,11]*3,b[:,10]*2]
            dist=abs(vec[inside,None]-vec[anchor]).mean(2).min(1)
            hit=(dist<1.3)&(b[inside,11]>.65)&(b[inside,4]>-3)&(x[inside,8]>-3)
            if k=="groove" and (hit[:2].any() or not hit[2:5].all()):continue
            if b[inside[-1],11]<.55 or hit.sum()<5 or not np.any(np.convolve(hit.astype(int),np.ones(4),'valid')==4):continue
            if b[inside[hit],11].mean()<1 or x[inside[hit],1].mean()<-9:continue
            score=level-1.5*(8-int(hit.sum()))
            out[j][2:]=['drop',round(max(v,min(94.,score)),2)]
            break
    return out

def groove_return(rows,e,b):
    """A bass bed between a break and a build may lack sustained kick drive."""
    step=float(np.median(np.diff(e)))
    if len(rows)<4 or not np.isfinite(step) or step<=0:
        return rows
    def pulse(t,u):
        w=np.maximum(0,np.minimum(e[1:],u)-np.maximum(e[:-1],t))
        return np.average(b[:,11],weights=w) if w.sum()>0 else np.nan
    anchors=[pulse(t,u) for t,u,k,v in rows if k=='drop' and v>=82 and u-t>=step*6]
    if len(anchors)<2:
        return rows
    base=float(np.median(anchors))
    if not base>=.9:
        return rows
    result=[list(r) for r in rows]
    for i,(t,u,k,v) in enumerate(rows):
        if k!='drop' or v>=80 or i==0 or i+1==len(rows) or u-t<step*15.9:
            continue
        if rows[i-1][2] not in ('break','breakdown') or rows[i+1][2] not in ('build','groove'):
            continue
        w=np.maximum(0,np.minimum(e[1:],u)-np.maximum(e[:-1],t))
        drive=pulse(t,u)
        if w.sum()<=0 or not drive<.55*base or np.average(b[:,8],weights=w)<.60:
            continue
        # Preserve a short, clear release even when the phrase average is weak.
        if any(pulse(a,a+4*step)>=.80*base for a in np.arange(t,u-4*step+.01,step)):
            continue
        result[i][2:]=['groove',round(min(float(v),64+10*drive/base),2)]
    return result


def sustain_release(rows,e,x,b):
    """Recover bass-heavy continuation where the weak-pulse fallback capped a drop."""
    out=[list(r) for r in rows]
    step=float(np.median(np.diff(e)))
    for j in range(1,len(rows)-1):
        t,u,k,v=rows[j]
        prev,nxt=rows[j-1],rows[j+1]
        if k!='breakdown' or v>45 or prev[2]!='drop' or prev[3]<80 or u-t<step*4-.01:
            continue
        def avg(start,end):
            w=np.maximum(0,np.minimum(e[1:],end)-np.maximum(e[:-1],start))
            if w.sum()<=0:return np.full(4,np.nan)
            return np.average(np.c_[b[:,8],x[:,0],x[:,8],b[:,10]],axis=0,weights=w)
        cover,low,level,hit=avg(t,u)
        prior=avg(prev[0],t)
        tail=avg(u,min(nxt[1],u+step*2))
        if not (cover>=.85 and low>=-6 and level>=-3.5 and hit>=.65
                and level>=prior[2]-2 and low>=prior[1]-1 and tail[1]<low-8):
            continue
        # Retain less energy than the preceding kick-led release.
        score=prev[3]+3*min(0.,level-prior[2])-9*max(0.,1-hit/max(prior[3],.01))
        out[j][2:]=['drop',round(float(min(prev[3],score)),2)]
    return out


def paired_kicks(rows,e,x,b):
    """Protect sustained kick patterns across adjacent full Drop phrases."""
    step=float(np.median(np.diff(e)))
    out=[list(r) for r in rows]
    if not 1.30<=step<=1.66:
        return out
    support={}
    for i,(t,u,k,v) in enumerate(rows):
        if k!='drop' or not 64<=v<80 or abs((u-t)/step-8)>.04:
            continue
        ix=((e[1:]+e[:-1])/2>=t)&((e[1:]+e[:-1])/2<u)
        if ix.sum()!=8:continue
        coverage,attack,pulse=b[ix,8],b[ix,10],b[ix,11]
        if (coverage.mean()>=.50 and attack.mean()>=1.65 and pulse.mean()>=1.15
            and (pulse>=1).sum()>=4 and np.min(pulse[:2])>.8
            and x[ix,8].mean()>-6 and x[ix,0].mean()>-13):
            support[i]=float(76+4*pulse.mean()+2*attack.mean())
    for i,score in support.items():
        if i-1 in support or i+1 in support:
            v=float(rows[i][3]);weight=min(1.,(80-v)/8)
            out[i][3]=round(v+weight*(min(90.,score)-v),2)
    return out


def kick_entry(rows,e,x,b):
    """Recover a sparse kick-led release after a build, using its continuation."""
    out=[list(r) for r in rows]
    center=(e[1:]+e[:-1])*.5
    step=np.median(np.diff(e))
    for i in range(1,len(rows)-1):
        t,u,k,v=rows[i]
        a,end,kind,energy=rows[i+1]
        if not (k=='groove' and v<72 and rows[i-1][2]=='build'
                and kind=='drop' and energy>=80 and abs(a-u)<.001
                and u-t>=step*7.9 and end-a>=step*7.9):
            continue
        ix=(center>=t)&(center<u)
        nx=(center>=a)&(center<a+8*step)
        if ix.sum()<8 or nx.sum()<7:
            continue
        low=np.median(x[ix,0]);level=np.median(x[ix,8])
        delta=abs(low-np.median(x[nx,0]))
        if (b[ix,11].min()>1.25 and b[ix,8].min()>.60 and low>-11
                and level>-5 and delta<2 and np.median(b[nx,11])>1.25
                and np.median(x[ix,4])<-9):
            out[i][2:]=['drop',round(float(min(92,energy-2-1.5*delta)),2)]
    return out



def bass_ramp(rows,e,x,b,beat):
    """Separate a straight drum ramp from the following syncopated bass drop."""
    out=[list(row) for row in rows]
    centers=(e[:-1]+e[1:])*.5
    for i,(t,u,k,v) in enumerate(rows[:-1]):
        a,end,kind,energy=rows[i+1]
        if (k!='drop' or kind!='drop' or abs(a-u)>.001 or abs(u-t-32*beat)>.003
                or end-a<32*beat-.003 or v>=72 or energy<80 or energy-v<15):
            continue
        lead=(centers>=t)&(centers<u)
        hit=(centers>=a)&(centers<a+32*beat)
        if lead.sum()!=8 or hit.sum()!=8:
            continue
        pulse=b[lead,11]
        low=x[lead,0]
        if (np.median(pulse[:3])>1.4 and np.median(pulse[-2:])<.9
                and low[-1]<-20 and low[-1]<np.median(low[:3])-10
                and b[lead,8].mean()<.5 and b[hit,8].mean()>.65
                and x[hit,0].mean()>low.mean()+4 and b[hit,11].mean()<1.):
            out[i][2]='build'
    return out


def split_bass_return(rows,e,x,b,beat):
    """A stop separates two strong bass phrases before the low end fades."""
    centers=(e[:-1]+e[1:])*.5
    out=[]
    i=0
    while i<len(rows):
        t,u,k,v=rows[i]
        if (i+1<len(rows) and k in ('groove','drop') and v<72
                and abs(u-t-32*beat)<.003 and rows[i+1][2] in ('build','groove')):
            a,end,_,_=rows[i+1]
            ids=np.flatnonzero((centers>=t)&(centers<end))
            if (abs(a-u)<.001 and abs(end-a-32*beat)<.003 and len(ids)==16
                    and abs(e[ids[7]]-t-28*beat)<.003 and abs(e[ids[12]]-u-16*beat)<.003):
                first,stop,second,fade=ids[:7],ids[7],ids[8:12],ids[12:]
                both=np.r_[first,second]
                if (x[stop,0]<-22 and b[stop,8]<.2 and x[stop,8]<-7
                        and b[both,8].min()>.85 and b[both,11].min()>.4
                        and x[both,0].min()>-7 and x[both,8].min()>-4
                        and b[fade[-2:],8].max()<.15 and x[fade[-2:],0].max()<-20):
                    cut,off=float(e[stop]),float(e[fade[0]])
                    def energy(idx):
                        return round(float(np.clip(72+16*b[idx,8].mean()+x[idx,0].mean()*.5,72,92)),2)
                    out.extend([[t,cut,'drop',energy(first)],
                                [cut,u,'break',round(float(np.clip(52+x[stop,0],10,32)),2)],
                                [u,off,'drop',energy(second)],
                                [off,end,'breakdown',round(float(np.clip(54+x[fade,0].mean(),12,42)),2)]])
                    i+=2
                    continue
        out.append(rows[i])
        i+=1
    return out


def align_build_pickup(rows,e,x,b,beat):
    """Move one transition bar back only if the build actually starts late."""
    result=[list(row) for row in rows]
    bar=4*beat
    centers=(e[:-1]+e[1:])*.5
    for i in range(1,len(rows)-2):
        prev,build,stop,drop=rows[i-1:i+3]
        t,u=build[:2]
        if (build[2]!='build' or stop[2]!='break' or drop[2]!='drop'
                or abs(prev[1]-t)>.001 or abs(u-stop[0])>.001
                or abs(stop[1]-drop[0])>.001 or abs(u-t-8*bar)>.003
                or abs(stop[1]-u-bar)>.003 or t-prev[0]<bar-.003):
            continue
        ids=np.flatnonzero((centers>=t-bar)&(centers<u))
        if len(ids)!=9 or abs(e[ids[1]]-t)>.003:
            continue
        level=x[ids,8]
        mid=x[ids,4]
        # First bar still resembles the preceding accompaniment. Require
        # both a sharp onset and sustained activity from the second bar.
        if (abs(mid[1]-mid[0])<2 and abs(level[1]-level[0])<3
                and level[2]-level[1]>3 and mid[2]-mid[1]>3
                and np.median(level[2:])-level[1]>2.5
                and np.median(mid[2:])-mid[1]>3 and b[ids[1],11]<.6):
            result[i-1][1]=result[i][0]=t+bar
    return result


def join_build_halves(rows,beat):
    # Work backwards so an odd chain ends with a complete pair at the drop.
    out=[]
    for t,u,k,v in reversed(rows):
        if (k=='build' and abs(u-t-16*beat)<=.003 and out
                and out[-1][2]=='build' and abs(out[-1][0]-u)<=.001
                and abs(out[-1][1]-out[-1][0]-16*beat)<=.003
                and abs(out[-1][1]-t-32*beat)<=.003):
            a,end,_,w=out.pop()
            out.append([t,end,k,round((v+w)/2,3)])
        else:
            out.append([t,u,k,v])
    return out[::-1]


def steady_phrase(e,x,b,t,u):
    """Two matching 16-beat bass phrases, without growing transient activity."""
    centers=(e[1:]+e[:-1])*.5
    ix=(centers>=t)&(centers<u)
    if ix.sum()!=8 or abs((u-t)/np.median(np.diff(e))-8)>.05:
        return False
    bass=x[ix,0]
    attack=x[ix,26]
    return (np.mean(abs(bass[:4]-bass[4:]))<1.0
            and np.max(b[ix,11])<.35 and np.mean(attack)<.55
            and np.mean(attack[4:])<=np.mean(attack[:4])
            and np.mean(x[ix,23:26][4:])<=np.mean(x[ix,23:26][:4]))


def predict(m,e,x,b,beatdata):
 steady=set()
 y=model.basis(context(x,b),m)@m['coef']
 step=np.median(np.diff(e))
 cuts=boundary145.partition(e,y,beatdata,x,b)
 out=[]
 support=segment_scores(m,e,x,b,list(zip(cuts,cuts[1:])))
 for t,u in zip(cuts,cuts[1:]):
  weight=np.maximum(0,np.minimum(u,e[1:])-np.maximum(t,e[:-1]))
  p=np.average(y[:,:-1],axis=0,weights=weight)
  p=.60*p+.40*support[len(out)]
  if t==0:p[0]+=.55
  if t>e[-1]*.24:p[0]=-1
  if u<e[-1]*.75:p[-1]=-1
  if u-t<=step*1.5 and 0<t and u<e[-1]:p[5]+=.22
  ty=str(classes[p.argmax()])
  # In a close build/verse decision, a repeated backing without a ramp
  # supports the verse only if the classifier already ranks it second.
  if (ty=='build' and np.argsort(p)[-2]==1 and p[3]-p[1]<.10
      and steady_phrase(e,x,b,t,u)):
   steady.add((t,u))
  out.append([t,u,ty,0])
 energy={key:m[key] for key in ('mu','sd','rand','high')}
 energy['coef']=m['energy']
 rows=refine(infer.aggregate(dict(energy),e,x,b,out),step)
 rows=plateau(calibrate(rows,e,x,b,np.clip(model.basis(context(x,b),m)@m['dj'],0,100)),e,x,b)
 rows=energy145.predict(m,e,x,b,rows)
 rows=align32(layer.post(e,x,b,rows,type145.scores(m,e,x,b,rows)),step/4)
 rows=late_drop(repeated_builds(rows,e,x,b),e,x,b)
 rows=groove_return(adjacent_release(phrase_contrast(rows,e,x,b),e,x,b),e,b)
 from .dynamics398 import dynamics
 rows=dynamics(paired_kicks(sustain_release(rows,e,x,b),e,x,b),e,x,b)
 for row in rows:
  if row[2]=='build' and (row[0],row[1]) in steady:
   row[2]='verse'
 rows=join_build_halves(kick_entry(rows,e,x,b),step/4)
 rows=bass_ramp(rows,e,x,b,step/4)
 rows=split_bass_return(rows,e,x,b,step/4)
 return align_build_pickup(rows,e,x,b,step/4)

def analyze(path,grid):
 bpm=60/grid['beat_len']
 e,x=model.features(path,bpm,grid['anchor'])
 b=infer.bass(path,bpm,e)
 from erlib.scanner import decode
 from . import phase
 sig,sr,_=decode(path)
 beatdata=phase.raw(sig,sr,grid)
 with np.load(root/'Nine145.npz') as m:
  return predict(dict(m),e,x,b,beatdata)
def train():
 meta=json.loads((root/'labels.json').read_bytes())
 records=[]
 for key,name,ref,bpm in meta:
  with np.load(root/'cache'/f'{key}.npz') as z:
   records.append((key,z['e'],z['x'],z['b'],ref))
 results=[];rows=[]
 for key,name,ref,bpm in meta:

  _,e,x,b,_=next(a for a in records if a[0]==key)
  exclude={'old13','old16'} if key in ('old13','old16') else {key}
  m=fit([a for a in records if a[0] not in exclude])
  with np.load(root/'phase'/f'{key}.npz') as z:pred=predict(m,e,x,b,(z['beat'],z['s']))
  clean=[[t,u,k,v or 0] for t,u,k,v in ref]
  mae,acc,f1=model.metrics(clean,pred,120/bpm)
  results.append([key,name,round(bpm,3),round(acc,2),round(f1,2),round(mae,2) if ref[0][-1]!=None else ''])
  assert pred[0][0]==0 and pred[-1][1]==e[-1] and all(0<=v<=100 and u>t for t,u,k,v in pred) and all(a[1]==b[0] for a,b in zip(pred,pred[1:]))
  print(key,*results[-1][3:],len(pred))
  for src,segments in [('GPT',ref),('Nine145-LOO',pred)]:
   for t,u,k,v in segments:rows.append([key,name,src,t,u,k,round((u-t)*bpm/60,1),v])
 print('mean',np.mean([r[3:5] for r in results],0))
 for f,h,body in [('scores','ID,曲名,BPM,类型一致%,切点F1%,能量MAE',results),('sections','ID,曲名,来源,开始秒,结束秒,类型,拍数,能量',rows)]:
  with open(root/(f+'.csv'),'w',encoding='utf-8-sig',newline='') as fp:csv.writer(fp).writerows([h.split(',')]+body)
 print('energy',np.mean([r[-1:] for r in results if r[-1]!=''],0))
 np.savez_compressed(root/'Nine145.npz',**fit(records))
if __name__=='__main__':
 if len(sys.argv)==1:train()
 else:
  from erlib.scanner import decode
  import scan_grid
  path=sys.argv[1]
  x,sr,d=decode(path)
  from tempo import correct
  g,_=scan_grid._grid_and_feats(x,sr,d,path=path)
  g=correct(x,sr,g)
  from erlib.drop_dip import annotations
  rows=analyze(path,g)
  print(json.dumps(dict(bpm=g['bpm'],sections=rows,energy_dips=annotations(rows,x,sr,g['bpm']))))

