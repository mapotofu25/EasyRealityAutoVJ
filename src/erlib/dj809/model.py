import numpy as np
def features(path, bpm, anchor):
    import soundfile as sf
    x,sr=sf.read(path,always_2d=True,dtype='float32')
    if abs(len(x)/sr-sf.info(path).duration)>.1:
        from erlib.scanner import decode
        x,sr,_=decode(str(path))
    else:
        x=x.mean(1)
    dur=len(x)/sr
    size=2048
    bands=[30,90,180,400,1000,2500,5500,10000,16000]
    blocks=[]
    for i in range(0,len(x)-size+1,size*512):
        y=x[i:i+size*512]
        a=y[:len(y)//size*size].reshape(-1,size)
        power=abs(np.fft.rfft(a*np.hanning(size)))**2
        blocks.append(np.column_stack([power[:,int(l*size/sr):int(h*size/sr)].sum(1) for l,h in zip(bands,bands[1:])]+[power.sum(1)]))
    db=10*np.log10(np.vstack(blocks)+1e-10)
    level=np.clip(db-np.percentile(db,92,axis=0),-48,12)
    step=240/bpm
    edges=np.r_[0,np.arange(anchor%step,dur,step),dur]
    edges=edges[np.r_[True,np.diff(edges)>.12]]
    edges[-1]=dur
    rows=[]
    for t,u in zip(edges,edges[1:]):
        a=level[int(t*sr/size):max(int(t*sr/size)+1,int(u*sr/size))]
        rows.append(np.r_[a.mean(0),a.std(0),np.maximum(0,np.diff(a,axis=0)).mean(0) if len(a)>1 else np.zeros(9),np.percentile(a[:,-1],[10,90])])
    f=np.array(rows)
    def shift(n):
        return f[np.clip(np.arange(len(f))+n,0,len(f)-1)]
    prev=(shift(-1)+shift(-2))/2
    nxt=(shift(1)+shift(2))/2
    pos=edges[:-1]/dur
    return edges,np.column_stack([f,f-prev,nxt-f,np.abs(f-shift(-1)),pos,np.exp(-pos*10),np.exp((pos-1)*10)])

from pathlib import Path
import csv,json
from collections import defaultdict

def prepare(rows,edges):
    mids=(edges[1:]+edges[:-1])/2
    idx=np.searchsorted([r[0] for r in rows],mids,side='right')-1
    typ=np.array([rows[i][2] for i in idx])
    energy=np.array([rows[i][3] for i in idx])
    boundary=np.zeros(len(idx))
    for row in rows[1:]:
        boundary[np.argmin(abs(edges[:-1]-row[0]))]=1
    return energy,typ,boundary

def basis(x,m):
    z=np.clip((x-m['mean'])/m['std'],-4,4)
    return np.c_[np.ones(len(z)),z,np.maximum(z@m['proj'],0)]

def metrics(ref,est,tol):
    t=np.unique([v for r in ref+est for v in r[:2]])
    t=t[t<=min(ref[-1][1],est[-1][1])]
    e,k,_=prepare(ref,t)
    f,g,_=prepare(est,t)
    dt=np.diff(t)
    a=[r[0] for r in ref[1:]]
    b=[r[0] for r in est[1:]]
    i=j=hit=0
    while i<len(a) and j<len(b):
        if abs(a[i]-b[j])<=tol:
            hit+=1;i+=1;j+=1
        elif a[i]<b[j]:i+=1
        else:j+=1
    return [np.average(abs(e-f),weights=dt),np.average(k==g,weights=dt)*100,200*hit/max(1,len(a)+len(b))]

