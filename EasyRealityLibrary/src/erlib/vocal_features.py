"""Offline vocal features for paired build/drop review."""
import numpy as np
from .auto_build import isolate
from .drop_dip import clear_release, dip_db


def probs(y, detector):
    frames = y[:len(y)//512*512].reshape(-1,512).astype('f')
    ctx = np.vstack([np.zeros((1,64),'f'), frames[:-1,-64:]])
    h = np.zeros((1,1,128),'f')
    p = detector.run(None,dict(input=np.c_[ctx,frames],h=h,c=h))[0].ravel()
    return p


def stats(p):
    parts = np.array_split(p,8)
    means = np.array([q.mean() for q in parts])
    return [p.max(),p.mean(),p.std(),(p>.5).mean(),(p>.8).mean(),
            means.max(),means[-1],means[:-1].mean(),np.median(means)]


def features(sig, drop, sr, beat, detector):
    y = np.interp(np.arange(0,len(sig),sr/16000),np.arange(len(sig)),sig)
    band = np.fft.rfft(y)
    hz = np.fft.rfftfreq(len(y),1/16000)
    band[(hz<220)|(hz>4800)] = 0
    voice = np.fft.irfft(band,n=len(y))
    voice /= max(np.max(abs(voice)),1e-6)
    washed = isolate(sig,sr,beat)
    raw = probs(washed,detector)
    views = [raw,probs(voice,detector),probs(y,detector),
             probs(np.interp(np.arange(0,len(voice),.82),np.arange(len(voice)),voice),detector),
             probs((voice+.65*washed)*.6,detector)]
    f = [v for p in views for v in stats(p)]
    # Compare identical beat positions, retaining recurrent vocal samples.
    frames = np.lib.stride_tricks.sliding_window_view(voice,512)[::160]
    mag = abs(np.fft.rfft(frames*np.hanning(512)))[:,8:130]
    mag /= np.maximum(1e-6,np.linalg.norm(mag,axis=1,keepdims=True))
    for beats in [.25,1,2,4,8]:
        lag = round(100*beats*beat)
        sim = (mag[lag:]*mag[:-lag]).sum(1)
        f.extend([sim.mean(),sim.std(),np.quantile(sim,.85)])
    n = round(sr*beat)
    impact = np.r_[sig[-16*n:],drop[:16*n]].reshape(32,n)
    freq = np.fft.rfftfreq(n,1/sr)
    power = abs(np.fft.rfft(impact))**2/n**2
    for lo,hi in [(30,180),(200,3200),(3500,7500)]:
        db = 10*np.log10(1e-10+power[:,(freq>=lo)&(freq<hi)].sum(1))
        a,b,c,d = np.median(db.reshape(4,8),axis=1)
        f.extend([b-a,c-b,d-c,c,np.std(db[:16]),np.std(db[16:])])
    return np.asarray(f,dtype='f')
