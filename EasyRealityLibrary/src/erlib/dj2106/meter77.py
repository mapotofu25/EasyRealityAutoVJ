"""Check competing pulse rates before recomputing the anchor and all sections."""
import numpy as np

def choose(bpm,tag,ratios,scores):
 if not 60<=bpm<=220:return bpm
 def at(b):
  return next(((np.asarray(s),np.asarray(t)) for k,s,t in scores if abs(k-b)<.01),None)
 current=at(bpm)
 if current is None:return bpm
 a,qa=current
 if tag and abs(tag-bpm)<1.2:return bpm
 # Check 3:2 before half-time: at 2/3 speed every other click also lines up.
 fast=at(bpm*1.5)
 if not tag and fast is not None and a[0]<.1 and fast[0][0]>.85 and min(fast[1])>.7 and fast[0][2:5].mean()>.8:
  return bpm*1.5
 half=at(bpm/2)
 if bpm>=120 and half is not None:
  b,qb=half
  # A sparse alternate kick alone is common in DnB. Require periodicity too.
  supported=tag and abs(2*tag-bpm)<=.25
  ratio=max(ratios[:2])
  if (supported and 0<=ratio<.25 and b[0]>a[0]+.10 and min(qb)>.12 and b[2:5].mean()>a[2:5].mean()-.08):
   return bpm/2
  if (not tag and 0<=ratio<.12 and b[0]>.85 and b[0]>a[0]+.25 and min(qb)>.32 and b[2:5].mean()>.5):
   return bpm/2
 if not tag and a[0]<0 and 80<=bpm*.75<=165:
  pair=at(bpm*.75)
  if pair is not None and pair[0][0]>.85 and min(pair[1])>.65 and pair[0][2:5].mean()>.8:return bpm*.75
 for alt in [bpm*1.5,bpm*2/3]:
  if not (tag and abs(alt-tag)<=1.1 and 60<=alt<=220):continue
  pair=at(alt)
  if pair is None:continue
  b,qb=pair
  if min(qb)>.28 and b[0]>a[0]+.055 and b[2:5].mean()>a[2:5].mean()+.045 and b[5]>a[5]+.035:
   return round(alt,5)
 return bpm

def resolve(path,x,sr,bpm,analysis,meter):
 tag=None
 if path:
  try:
   import mutagen
   m=mutagen.File(path,easy=True)
   tag=float((m.get('bpm') or m.get('tempo') or m.get('TBPM'))[0])
   if not 40<=tag<=320:tag=None
  except Exception:pass
 if tag and min(abs(tag-bpm*z) for z in (.5,1.5,2/3))>1.1:return bpm
 if not tag and bpm<120:return bpm
 options=[bpm]+[bpm*z for z in (.5,1.5,2/3,.75) if 60<=bpm*z<=220 or (not tag and z==1.5 and bpm*z<=240)]
 if len(x)/sr<96*60/bpm:return bpm
 return choose(bpm,tag,meter(x,sr,bpm),analysis(x,sr,options))
