import numpy as np
def bass(path,bpm,edges):
    from erlib.scanner import decode
    x,sr,d=decode(str(path))
    hop=round(sr*.01)
    n=hop*6
    frames=np.lib.stride_tricks.sliding_window_view(np.asarray(x,dtype=np.float32),n)[::hop]
    win=np.hanning(n).astype('float32')
    spec=np.vstack([np.abs(np.fft.rfft(frames[k:k+1024]*win,axis=1)[:,:14])**2 for k in range(0,len(frames),1024)])
    bands=np.array([spec[:,2:6].sum(1),spec[:,6:11].sum(1)]).T
    ref=np.percentile(np.mean(x[:len(x)//n*n].reshape(-1,n)**2,axis=1),95)
    db=10*np.log10(1e-9+bands*2/(np.sum(win**2)*n*max(ref,1e-10)))
    db=np.clip(db,-55,6)
    lag=round(60/bpm*sr/hop)
    v=db[:,0]
    attack=np.clip(v-np.roll(v,5),0,25)
    phase=np.arange(len(v))%lag
    vec=np.exp(2j*np.pi*phase/lag)
    out=[]
    for t,u in zip(edges,edges[1:]):
        sl=slice(int(t*sr/hop),int(u*sr/hop))
        z=db[sl]
        q=z[:,0]
        hit=attack[sl]*(q>-14)
        out.append(np.r_[np.percentile(z,[20,50,85,95],axis=0).ravel(),np.mean(q>-10),np.mean(q>-17),np.mean(hit),abs(np.mean(hit*vec[sl])),np.mean(hit>6),np.mean((q>-10)&(np.roll(q,lag)>-10)),np.std(q)])
    return np.array(out,dtype='float32')

from pathlib import Path
from . import model
import json,sys
def inputs(x,b):
    return np.c_[b,b[:,4]-b[:,0],b[:,4]-b[:,5],x[:,:9],x[:,18:20],x[:,27:29],x[:,29:31],x[:,58:60]]
def basis(m,a):
    z=np.clip((a-m['mu'])/m['sd'],-3,3)
    return np.c_[np.ones(len(z)),z,np.maximum(0,z@m['rand'])]
def aggregate(m,e,x,b,segments):
    raw=np.clip(basis(m,inputs(x,b))@m['coef'],0,100)
    high=basis(m,inputs(x,b))@m['high']
    raw=np.where(high>.45,np.maximum(raw,83),raw)
    support=np.maximum(b[:,11]/1.1,b[:,10]/2)
    raw=np.where((b[:,8]<.22)&(support<.55),np.minimum(raw,40),raw)
    raw=np.where((b[:,10]<.85)&(b[:,11]<.4)&(b[:,4]<-8),np.minimum(raw,28),raw)
    result=[]
    for t,u,ty,_ in segments:
        weights=np.maximum(0,np.minimum(e[1:],u)-np.maximum(e[:-1],t))
        energy=np.average(raw,weights=weights)
        result.append((t,u,ty,round(float(energy),2)))
    return result


