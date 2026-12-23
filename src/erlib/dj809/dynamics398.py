"""Phrase-level dynamics after the local energy regressor."""
import numpy as np

def dynamics(rows,e,x,b):
    output=[]
    step=np.median(np.diff(e))
    for i,(t,u,k,v) in enumerate(rows):
        mask=((e[:-1]+e[1:])/2>=t)&((e[:-1]+e[1:])/2<u)
        prior=output[-1][2] if output else ''
        following=rows[i+1][2] if i+1<len(rows) else ''
        if mask.sum()>=6 and u-t>=5.9*step:
            bass,pulse,low,level=np.mean(np.c_[b[:,8],b[:,11],x[:,0],x[:,8]][mask],0)
            # Keep quiet rolls below show energy even with bright synth or vocals.
            if k=='build' and level>-11:
                v=max(v,min(51,30+1.8*(level+10)+.45*(max(-25,low)+25)))
            if k=='breakdown' and level>-11 and low>-18:
                v=max(v,min(40,26+.9*(low+18)))
            if k=='breakdown' and bass>.78 and level>-4 and low>-9:
                k='groove'
                v=max(v,66)
            if k=='groove' and level>-5 and bass>.65 and pulse>.88 and prior=='drop' and v>=75:
                k='drop'
            if k=='groove' and level>-3 and bass>.66 and pulse>.4 and prior=='drop' and v>=73 and low>-11:
                k='drop'
            if k=='drop' and level>-3 and low>-10 and bass>.65 and pulse>.4:
                v=max(v,81)
            if k=='drop' and level>-5 and low>-10 and pulse>.88 and bass>.6:
                v=max(v,80)
            if k=='build' and level>-2.5 and bass>.88 and pulse>.68 and low>-5 and following in ('break','drop'):
                k='drop'
                v=max(v,85)
            if k=='outro' and prior=='drop' and following=='outro' and v>=80 and pulse>.85 and bass>.7 and level>-4:
                k='drop'
        output.append([t,u,k,float(v)])
    return output