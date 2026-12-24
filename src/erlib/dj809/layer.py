import numpy as np
from . import type145 as typ
def kick_run(e,x,b,rows):
 # Protect consecutive kick-led drops from a bright synth being read as vocals.
 strong=set()
 centers=(e[:-1]+e[1:])*.5
 for i,(t,u,k,v) in enumerate(rows):
  if k!='drop' or v<72:
   continue
  ix=(centers>=t)&(centers<u)
  if ix.sum()<6:
   continue
  pulse=b[ix,11]
  if (pulse.mean()>=1.85 and np.mean(pulse>1.4)>=.75
      and x[ix,0].mean()>-11 and x[ix,8].mean()>-4.5):
   strong.add(i)
 return {i for i in strong if i-1 in strong or i+1 in strong}


def bass_driven(rows,e,x,b):
    """Protect adjacent bass-led drops. Keep a genuine final stop separate."""
    centers=(e[1:]+e[:-1])*.5
    step=np.median(np.diff(e))
    support={}
    for i,(t,u,k,v) in enumerate(rows):
        if k!='drop' or u-t<7.99*step:
            continue
        ix=np.flatnonzero((centers>=t)&(centers<u))
        if len(ix)<8:
            continue
        tail=ix[-1]
        stop=(abs(e[tail+1]-u)<.003 and abs(e[tail+1]-e[tail]-step)<.003
              and x[tail,0]<-24 and x[tail,8]<-9 and b[tail,8]<.3)
        body=ix[:-1] if stop else ix
        strong=(b[body,8]>.75)&(b[body,11]>.95)&(x[body,0]>-11)
        if strong.mean()>=.85 and strong[:2].all() and x[body,8].mean()>-5:
            support[i]=(float(np.mean(b[body,8])),float(e[tail]) if stop else None)
    extensions={}
    for i,(coverage,stop) in support.items():
        if stop is not None or i+1>=len(rows) or i==0 or coverage<.85:
            continue
        t,u,k,v=rows[i+1]
        if (rows[i-1][2] not in ('build','break') or k!='breakdown'
                or abs(t-rows[i][1])>.001 or u-t<7*step):
            continue
        ix=np.flatnonzero((centers>=t)&(centers<u))
        head,tail=ix[:4],ix[4:]
        if (len(tail)>=3 and abs(e[tail[0]]-t-4*step)<.003
                and np.min(b[head,11])>1 and np.min(b[head,8])>.65
                and np.min(x[head,0])>-10
                and np.max(b[tail,8])<.3 and np.median(x[tail,0])<-20):
            extensions[i]=(t,float(e[tail[0]]),u)
    return {i:v for i,v in support.items() if i+1 in support or i-1 in support or i in extensions},extensions


def post(e,x,b,rows,s):
 step=np.median(np.diff(e)); bpm=240/step
 vocal,p,nn,tr=s
 z=typ.song(e,x,b)
 # For long, midrange-rich material, preserve recurring vocal sections.
 mid=np.clip((min(z[2],z[3])+.6)/1.,0,1)
 length=np.clip((e[-1]-260)/60,0,1)
 strength=mid*length*np.clip((z[4]+13)/3,0,1)
 out=typ.decode(rows,(vocal*strength*.5,p,nn,tr),.32,.18,.06,1.45)
 bass_runs,extensions=bass_driven(out,e,x,b)
 stops={}
 continuations={}
 protected=kick_run(e,x,b,out)
 for j,(t,u,k,v) in enumerate(out):
  w=np.maximum(0,np.minimum(u,e[1:])-np.maximum(t,e[:-1]))
  c,a,h,db,lo,peak=np.average(np.c_[b[:,8],b[:,10],b[:,11],x[:,8],x[:,0],b[:,4]],weights=w,axis=0)
  m=np.average(x[:,:27],weights=w,axis=0)
  if bpm<185 and strength>.5 and vocal>.20 and k in ('drop','build','verse','chorus','groove'):
   # A prominent, sustained mid band over a recurring backing can indicate a refrain.
   if k=='drop' and v<75 and m[3]<-8:
    k='outro' if t>e[-1]*.8 else 'groove'
   elif k in ('drop','groove','verse') and m[4]>-4.7 and m[5]>-5 and m[3]>-7 and u-t>=4*step:
    if j not in protected:k='chorus'
   elif k=='drop' and m[3]>-5.5 and m[4]<-5 and u-t>=4*step:
    k='verse'
   elif k=='drop' and m[4]<-7 and u-t>=4*step:k='groove'
   if k=='outro' and j>0 and out[j-1][2]=='chorus' and m[4]>-4 and db>-3:k='chorus'
   if k in ('groove','verse') and j+1<len(out) and out[j+1][2]=='chorus' and v<65 and m[5]>-5:k='chorus'
   if k=='break' and u-t>step*6 and db>-5:k='verse'
   if k=='verse' and j+1<len(out) and out[j+1][2]=='break' and m[5]>-3:k='build'
  if k=='drop' and m[4]<-7 and v<75 and db<-3:
   if j in bass_runs:
    coverage,stop=bass_runs[j]
    v=max(v,min(88.,72.+14.*coverage))
    if stop is not None:stops[t]=(u,stop)
    if j in extensions:
     start,cut,end=extensions[j]
     continuations[start]=(cut,end)
   else:k='groove'
  if 155<=bpm<185:
   if k=='drop' and h>.75 and c>.65 and peak>-6 and db>-4:v=max(v,91)
   if k in ('groove','drop','chorus') and db>-2.2 and c>.74 and peak>-6:v=max(v,82)
   if k in ('groove','build') and db>-2.2 and c>.74 and peak>-6 and u<.72*e[-1]:k='drop'
   if k=='groove' and db<-3 and a<1.6:v=min(v,58)
  if k=='drop' and a>3 and h>1.5 and strength<.3 and (t<.22*e[-1] or t>.78*e[-1]) and bpm<150:
   k='groove';v=min(v,79)
  if k=='drop' and c>.85 and h<.4 and a<1.4 and m[5]<-7 and .25*e[-1]<t<.75*e[-1]:
   k='breakdown';v=min(v,43)
  if k=='drop' and j and out[j-1][2]=='breakdown' and h<.4 and a<1.4 and u-t>step*10:
   k='build';v=min(v,58)
  if k=='breakdown' and peak<-16:v=min(v,22)
  if k=='break' and c<.25 and lo<-18:v=min(v,31)
  out[j]=[t,u,k,round(v,2)]
 result=[]
 for row in protect(phrasing(out,e,x,b),e,x,b):
  t,u,k,v=row
  if (k=='breakdown' and t in continuations and continuations[t][1]==u
      and result and result[-1][2]=='drop' and result[-1][1]==t):
   cut=continuations[t][0]
   result[-1][1]=cut
   result.append([cut,u,k,round(float(np.clip(52+np.median(x[(e[:-1]>=cut)&(e[:-1]<u),0]),12,35)),2)])
  elif k=='drop' and t in stops and stops[t][0]==u:
   cut=stops[t][1]
   result.extend([[t,cut,k,v],[cut,u,'break',round(float(np.clip(50+x[np.searchsorted(e,cut),0],10,35)),2)]])
  else:result.append(row)
 return result
def phrasing(out,e,x,b):
 step=np.median(np.diff(e))
 if len(out)<2:return out
 t,u,k,v=out[0]
 # Retain a real silent lead-in before the first 32-beat phrase.
 if k=='intro' and u>step*12:
  start=np.where(x[:,8]>-12)[0]
  i=int(start[0]) if len(start) else 0
  if i>=2 and e[i]<step*4 and x[:i,8].mean()<-20:
   a=float(e[i]);m=float(e[i+8])
   if m+step*2<u and out[1][2]=='break' and v>25:
    out[:1]=[[0.,a,'intro',8.],[a,m,'groove',round(max(v,40),2)],[m,u,'build',round(min(65,v+16),2)]]
   elif m+step*4<u and x[i:i+8,0].mean()<-25 and np.median(x[:,8])<-7:
    out[:1]=[[0.,a,'intro',4.],[a,m,'intro',v],[m,u,'intro',v]]
  elif out[1][2]=='break' and u<step*19 and np.median(b[:8,8])>.7:
   m=float(e[9]);out[:1]=[[0.,m,'intro',v],[m,u,'build',min(56.,v+10)]]
 # Keep sustained low passages together if there is no kick return.
 merged=[]
 for t,u,k,v in out:
  if merged and merged[-1][2]==k=='breakdown' and abs(v-merged[-1][3])<7:
   a,_,_,w=merged[-1]
   merged[-1]=[a,u,k,round(((t-a)*w+(u-t)*v)/(u-a),2)]
  else:merged.append([t,u,k,v])
 return merged

def protect(rows,e,x,b):
 step=np.median(np.diff(e))
 out=[]
 for idx,(t,u,k,v) in enumerate(rows):
  inside=np.flatnonzero((e[:-1]>=t-.01)&(e[:-1]<u-.01))
  if v>=72 and len(inside)>3:
   if 72<=v<77 and b[inside,11].mean()<.62 and x[inside,8].mean()<-2.4:
    v=68.
   for j in inside[-4:]:
    if e[j]<t+step*2:continue
    span=inside[inside>=j]
    if u==rows[-1][1] and x[span,8].max()<-5 and x[span,8].mean()<-16:
     out.append([t,float(e[j]),k,v]);t=float(e[j]);v=14.;k='outro';break
    if u<rows[-1][1] and x[j,8]<-15 and b[j,4]<-20 and b[span,8].mean()<.28:
     out.append([t,float(e[j]),k,v]);t=float(e[j]);v=22.;k='break';break
    if len(span)>=3 and k=='drop' and x[span,8].max()<-4.5 and x[span,8].mean()<x[j-2:j,8].mean()-3 and b[span,8].mean()<.5:
     out.append([t,float(e[j]),k,v]);t=float(e[j]);v=45.;k='break';break
  out.append([t,u,k,v])
 return out

