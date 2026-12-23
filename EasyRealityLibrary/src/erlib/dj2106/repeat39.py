import numpy as np
def repeat_check(x,y,sr):
 y=np.asarray(y,dtype='float32')
 if y.ndim==2:y=y.mean(1)
 bl=60/x['bpm'];sec=x['sections'];rows=[]
 for j,(a,b) in enumerate(zip(sec,sec[1:])):
  t,u,k,e=a[:4]
  if k not in ('build','groove','drop') or b[2]!='drop' or b[3]<80 or e>=b[3]-8:continue
  if abs((u-t)/bl-32)>.12 or (b[1]-u)/bl<31.88 or abs(b[0]-u)>.02:continue
  if any(t<m['start']+(m['beats']+32)*bl-.02 and u>m['start']+.02 for m in x['marks']):continue
  n=round(4*bl*sr);p=round(t*sr);q=round(u*sr)
  if len(y)-q<8*n:continue
  v=np.stack([y[i:i+8*n].reshape(8,n) for i in (p,q)])
  power=np.mean(v*v,axis=2);db=10*np.log10(power+1e-10)
  h=round(.05*sr);f=v[:,:,:n//h*h].reshape(2,8,-1,h)
  bass=10*np.log10(np.mean(np.sum(abs(np.fft.rfft(f*np.hanning(h),axis=-1)[:,:,:,2:9])**2,axis=3),axis=2)+1e-9)
  corr=np.mean(v[0]*v[1],axis=1)/np.sqrt(power[0]*power[1]+1e-12)
  body=slice(2,7)
  gap=np.median(db[0,body])-max(db[0,:2])
  low=np.median(bass[0,body])-max(bass[0,:2])
  similar=(corr[body]>.77)&(abs(db[0,body]-db[1,body])<1.8)&(abs(bass[0,body]-bass[1,body])<2.5)
  if gap>=3 and low>=5 and similar.sum()>=4 and similar[0] and min(db[0,body])>np.median(db[1,body])-2.5:
   rows.append(dict(index=j,start=t,recovery=t+8*bl,end=u,body_energy=b[3],dip_beats=8,level_gap_db=round(float(gap),2),bass_gap_db=round(float(low),2),correlation=corr.round(3).tolist(),performance=False))
 return rows
