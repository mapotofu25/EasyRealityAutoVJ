import numpy as np

def review(rows,f):
 # Sustained bass can mask the absence of kick attacks. Require both a
 # matching groove elsewhere and a contrasting release in this recording.
 out=[list(row) for row in rows]
 f=np.asarray(f)
 strong=[j for j,(t,u,k,y) in enumerate(rows) if k=='drop' and y>=80 and f[j,10]>=1.5 and f[j,12]>=.10 and f[j,-1]>=4]
 groove=[j for j,(t,u,k,y) in enumerate(rows) if k=='groove' and 35<=y<72 and f[j,-1]>=4]
 if not strong or not groove:return out
 peak=np.median(f[strong,10])
 for i,(t,u,k,y) in enumerate(rows):
  if k!='drop' or y<72 or f[i,-1]<4:continue
  if f[i,8]<.8 or f[i,10]>min(1.,.4*peak) or f[i,11]>.65 or f[i,12]>.07:continue
  ix=[4,8,10,11,12,15,23]
  delta=np.abs(f[groove][:,ix]-f[i,ix]) / [3,.12,.45,.35,.04,3,2.5]
  dist=np.max(delta,axis=1)
  nearest=int(np.argmin(dist))
  if dist[nearest]>1:continue
  ref=groove[nearest]
  out[i][2]='groove'
  out[i][3]=round(float(np.clip(rows[ref][3]+(f[i,23]-f[ref,23])*1.5,35,70)),2)
 # Require sustained evidence across adjacent phrases. Isolated changes
 # separated by a stronger hit may be short stops within a true drop.
 changed={i for i,row in enumerate(out) if row[2]!=rows[i][2]}
 for i in changed:
  if i-1 not in changed and i+1 not in changed:out[i]=list(rows[i])
 return out
