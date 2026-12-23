from .classifier import classify
from erlib.dj809 import runtime,tempo,anchor669
from erlib.dj809.phrase1524 import align_phrases
from .tempo1677 import revise
import scan_grid
def auto_grid_analysis(path,x,sr,d):
 grid,_=scan_grid._grid_and_feats(x,sr,d,path=path)
 grid=anchor669.align_slow(x,sr,revise(x,sr,tempo.correct(x,sr,grid),path))
 obj=runtime.analyze(path,x,sr,d,grid=grid)
 obj["grid"]=align_phrases(obj["grid"],obj["sections"])
 obj["grid"]["section_model"]="DJ2106"
 return obj
from erlib.auto_build import scan_marks
def analyze(path,x,sr,d,grid=None):
 obj=auto_grid_analysis(path,x,sr,d) if grid is None else runtime.analyze(path,x,sr,d,grid=grid)
 g=obj['grid'];s=obj['sections']
 g['section_model']='DJ2106'
 if len(s)<3 or d>1200:
  g['classification_mode']='base'
  obj['marks']=scan_marks(path,g,s) or []
  return obj
 from .flat47 import steady
 # Before generating automatic marks, check low-energy Build continuations.
 raw=dict(bpm=float(g['bpm']),marks=[],sections=[[a['t0'],a['t1'],a['type'],round(a['energy']*100,2)] for a in s])
 flat=set(steady(raw,x,sr))
 if flat:
  from .classifier import stats13
  import numpy as np
  mono=x.mean(1) if x.ndim==2 else x
  if sr!=48000 and sr!=44100:
   mono=np.interp(np.arange(0,len(mono),sr/44100),np.arange(len(mono)),mono)
   ls=stats13(mono,44100,raw['sections'])
  else:ls=stats13(mono,sr,raw['sections'])
  flat={j for j in flat if ls[j][1]<=3 and ls[j-1][1]<=3 and abs(ls[j][0])<2}
 checked=[dict(row,type='breakdown') if j in flat else row for j,row in enumerate(s)]
 m=scan_marks(path,g,checked) or []
 if isinstance(m,dict):m=[m]
 song=dict(duration=d,bpm=float(g['bpm']),marks=m,sections=[[a['t0'],a['t1'],a['type'],round(a['energy']*100,2),a.get('dip_beats',0)] for a in s])
 labels=classify(song,x,sr)
 from .repeat39 import repeat_check
 for row,k in zip(song['sections'],labels):row[2]=k
 evidence=repeat_check(song,x,sr)
 for e in evidence:
  j=e['index'];labels[j]='drop';s[j]['dip_beats']=8
  s[j]['energy']=e['body_energy']/100
  s[j]['tier']=s[j+1]['tier']
 from .flat47 import steady,candidates
 base_ids=set(candidates(dict(song,sections=[[a['t0'],a['t1'],a['type'],a['energy']*100] for a in s])))
 for row,k in zip(song['sections'],labels):row[2]=k
 corrected=[j for j in steady(song,x,sr) if j in base_ids]
 for j in corrected:labels[j]='breakdown'
 from .phrase59 import inspect_phrase
 for row,k in zip(song['sections'],labels):row[2]=k
 reviewed=inspect_phrase(song,x,sr)
 for j,k in reviewed.items():labels[j]=k
 diffs=[]
 for j,(a,k) in enumerate(zip(s,labels)):
  if a['type']!=k:diffs.append([j,a['t0'],a['type'],k])
  a['type']=k
 if any(k=='build' for k in reviewed.values()):
  # Let only newly validated build starts through the existing vocal/release checks.
  extra=scan_marks(path,g,s) or []
  if isinstance(extra,dict):extra=[extra]
  for mark in extra:
   if any(k=='build' and abs(s[j]['t0']-mark['start'])<.003 for j,k in reviewed.items()) and not any(abs(z['start']-mark['start'])<.003 for z in m):m.append(mark)
 from .theme01 import refine
 import sections as S
 s,events=refine(s,x,sr,g,S.tier_from_energy)
 from .buildup06 import review
 builds=review(s,x,sr,g)
 for info in builds:
  j=info['index']
  s[j]['type']='build'
  diffs.append([j,s[j]['t0'],'drop','build'])
 from .groove16 import review as check_groove
 changes=check_groove(s,x,sr,g)
 for j,k in changes:
  diffs.append([j,s[j]['t0'],s[j]['type'],k])
  s[j]['type']=k
 if events or builds or changes:
  m=scan_marks(path,g,s) or []
  if isinstance(m,dict):m=[m]
  diffs=[(j,t,a,b) for _,t,a,b in diffs for j,v in enumerate(s) if abs(v['t0']-t)<.003 and v['type']==b]
 obj.update(sections=s,sections_raw=[dict(row) for row in s],marks=m)
 return obj
