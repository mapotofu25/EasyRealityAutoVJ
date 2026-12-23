from .anchor669 import align_slow,post
from pathlib import Path
import os,sys,json,hashlib
os.environ.setdefault('OPENBLAS_NUM_THREADS','1')
import numpy as np
base=Path(__file__).resolve().parent
from .tempo669 import revise
import scan_core
from . import train,phase,model,infer,tempo
from erlib.scanner import decode
from erlib.auto_build import performance_candidates,detect
from erlib.drop_dip import annotations
from erlib.auto_build import build_groups
from .residual import calibrate
from .c4 import features,apply
def analyze(path,x,sr,d,grid=None):
 import sections as S
 automatic_grid = grid is None
 if grid is None:
  grid,_=scan_core._grid_and_feats(x,sr,d,path=path)
  grid=align_slow(x,sr,revise(x,sr,tempo.correct(x,sr,grid),path))
 else:
  grid=dict(grid)
 bpm=float(grid['bpm']);bl=60/bpm
 grid['beat_len']=bl
 grid.setdefault('anchor',0.)
 if not np.isfinite([bpm,bl,grid['anchor'],d]).all() or min(bl,d)<=0:raise ValueError('无效拍网')
 e,h=model.features(path,bpm,grid['anchor']);b=infer.bass(path,bpm,e)
 if not np.isfinite(b).all():raise ValueError('Non-finite bass features')
 rows=train.predict(dict(np.load(base/'Nine145.npz')),e,h,b,phase.raw(x,sr,grid))
 rows[-1][1]=d
 fixed=apply(rows,features(e,h,b,rows),dict(np.load(base/'model.npz')))
 fixed=post(fixed,x,sr,grid)
 fixed=calibrate(fixed,features(e,h,b,fixed),dict(np.load(base/'residual.npz')))
 from .build700 import refine
 fixed,ramps=refine(fixed,bl,lambda t,u:x[round(t*sr):round(u*sr)],sr)
 from .ctx785 import correct785
 pre_context=fixed
 fixed=correct785(fixed,features(e,h,b,fixed),dict(np.load(base/'context.npz')))
 from .release1456 import correct
 fixed=correct(fixed,features(e,h,b,fixed),dict(np.load(base/"release1456.npz")))
 from . import phrase1467 as phrase
 f=features(e,h,b,fixed)
 fixed=phrase.refine(fixed,f,phrase.predict(phrase.design(fixed,f),dict(np.load(base/"phrase1467.npz"))))
 dips=annotations(fixed,x,sr,bpm)
 from . import energy1472
 fixed=energy1472.apply(fixed,f,dict(np.load(base/"energy1472.npz")))
 from .sustain1481 import review
 fixed=review(fixed,f)
 groups=build_groups(fixed,bl)
 result=[]
 for t,u,k,y in fixed:
  if (not np.isfinite([t,u,y]).all() or not 0<=y<=100 or not 0<=t<u or
      k not in S.PHRASE_TYPES or abs(t-(result[-1]['t1'] if result else 0))>.003):
   raise ValueError('模型段落异常，保留原记录')
  energy=float(y)/100
  row=dict(t0=float(t),t1=float(u),type=str(k),energy=energy,tier=S.tier_from_energy(energy),name='')
  for dip in dips:
   if k=='drop' and abs(t-dip['start'])<.001:row['dip_beats']=8
  result.append(row)
 if not result or abs(result[-1]['t1']-d)>.003:raise ValueError('分段长度不完整')
 if automatic_grid:
  from .phrase1524 import align_phrases
  grid = align_phrases(grid, result)
 grid['section_model']='DJ1505'
 return dict(grid=grid,sections=result,sections_raw=[dict(a) for a in result])
