import numpy as np
def align_slow(x,sr,grid):
 bpm=grid['bpm'];bl=60/bpm
 if not (grid.get('previous_bpm') and bpm<=112 and grid.get('previous_bpm')>bpm):return grid
 n=round(.04*sr)
 a=x[:len(x)//n*n].reshape(-1,n)
 b=np.vstack([abs(np.fft.rfft(y*np.hanning(n)))**2 for y in np.array_split(a,12)])
 f=np.fft.rfftfreq(n,1/sr)
 bands=[30,100,200,500,1500,4000,10000]
 z=np.stack([b[:,(f>=l)&(f<h)].sum(1) for l,h in zip(bands,bands[1:])],axis=1)
 z=np.clip(10*np.log10((z+1e-8)/(np.percentile(z,90,axis=0)+1e-8)),-36,10)
 scores=[]
 for offset in range(4):
  origin=(grid['anchor']+offset*bl)%(4*bl)
  j=np.arange(origin,len(x)/sr,4*bl)
  edges=(j*sr/n).astype(int);w=round(2*bl*sr/n)
  jumps=[np.mean(abs(np.median(z[i-w:i],axis=0)-np.median(z[i:i+w],axis=0))) for i in edges if i>=w and i+w<len(z)]
  scores.append(float(np.mean(sorted(jumps,reverse=True)[:max(3,len(jumps)//8)])))
 if np.argmax(scores)==2 and scores[2]>1.3*max(scores[0],scores[1],scores[3]):
  return dict(grid,anchor=grid['anchor']+2*bl,phrase=(grid.get('phrase',0)+2)%8)
 return grid
def post(rows,x,sr,grid):
 bpm=grid['bpm']
 if bpm>112 or not grid.get('previous_bpm',0)>bpm:return rows
 n=round(sr*.05)
 a=x[:len(x)//n*n].reshape(-1,n)
 f=np.fft.rfftfreq(n,1/sr)
 level=np.concatenate([(abs(np.fft.rfft(z*np.hanning(n)))[:,(f>=30)&(f<=150)]**2).sum(1) for z in np.array_split(a,10)])
 db=10*np.log10(level+1e-12)
 def env(t,u):return db[max(0,round(sr*t/n)):round(sr*u/n)]
 bl=60/bpm
 out=[]
 for i,(t,u,k,y) in enumerate(rows):
  z=env(t,u)
  if k=='groove' and y>=78 and len(z)>100 and np.std(z)>4:
   for a,b,c,w in rows[:i]:
    if c!='drop' or w<78 or abs((b-a)-(u-t))>.1:continue
    ref=env(a,b);size=min(len(z),len(ref))
    if np.std(ref)>4 and np.corrcoef(ref[:size],z[:size])[0,1]>.85:
     k='drop';break
  out.append([t,u,k,y])
 for i,row in enumerate(out):
  t,u,k,y=row
  if i==0 or i+1>=len(out) or k!='groove' or not 16*bl<=u-t or y>=72:continue
  z=env(t,u)
  prev=env(*out[i-1][:2])
  if len(z)>80 and len(prev)>80 and np.std(z)<1.6 and np.std(prev)>4 and out[i+1][2] in ('groove','build'):
   row[2:]=['breakdown',min(y,46.)]
 result=[]
 for i,(t,u,k,y) in enumerate(out):
  if i and i+1<len(out) and out[i+1][2]=='drop' and k in ('build','groove') and y<72 and u-t>=16*bl:
   z=env(t,u-3*bl);gap=env(u-2*bl,u-bl)
   if len(gap) and np.mean(gap)<np.median(z)-15 and (k=='build' or out[i-1][2]=='breakdown'):
    result.extend([[t,u-2*bl,'build',y],[u-2*bl,u,'break',19.]])
    continue
  result.append([t,u,k,y])
 return result