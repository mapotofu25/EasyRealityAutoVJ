"""Local detector for 32-beat vocal builds."""
import math
from .drop_dip import dip_db, clear_release
import sys
from pathlib import Path
import numpy as np


def _drop_prefix(sections, index, onset, beat, check_energy):
    # Check only the continuous first 32 beats, independent of phrase splits.
    cursor = onset
    for j in range(index, len(sections)):
        part = sections[j]
        if part.get('type') != 'drop' or part.get('dip_beats') or part.get('energy_dips'):
            return False
        start, end = float(part['t0']), float(part['t1'])
        if not (math.isfinite(start) and math.isfinite(end)
                and abs(start-cursor) <= .001 and end > start):
            return False
        if check_energy:
            energy = part.get('energy')
            if isinstance(energy, bool) or not isinstance(energy, (int, float, np.floating)):
                return False
            if not .72 <= energy <= 1.0:
                return False
        cursor = end
        if cursor-onset >= 32*beat-.003:
            return True
    return False


def _candidates(sections, beat, existing, check_energy):
    if not math.isfinite(beat) or not .15 <= beat <= 1.5:
        return []
    result = []
    last = 0.0
    for i, row in enumerate(sections):
        try:
            t, u = float(row['t0']), float(row['t1'])
            if not (math.isfinite(t) and math.isfinite(u) and t >= 0 and t >= last-.001 and u > t):
                return []
            last = u
            if row.get('type') != 'build' or i+1 >= len(sections):
                continue
            drop_index = i+1
            # Existing libraries can retain the original split energy rows.
            tail_beats = next((n for n in (16, 4, 2)
                               if abs(u-t-(32-n)*beat) <= .003), None)
            if tail_beats is not None:
                tail = sections[i+1]
                a, b = float(tail['t0']), float(tail['t1'])
                types = ('build',) if tail_beats == 16 else ('break','build')
                if not (tail.get('type') in types and abs(a-u) <= .001
                        and abs(b-a-tail_beats*beat) <= .003):
                    continue
                u = b
                drop_index += 1
            if abs(u-t-32*beat) > .003:
                continue
            if not _drop_prefix(sections, drop_index, u, beat, check_energy):
                continue
            if any(float(m['start']) < t+32*beat-.001 and
                   float(m['start'])+float(m['beats'])*beat > t+.001 for m in existing):
                continue
            result.append(t)
        except (TypeError, KeyError, ValueError, AttributeError):
            return []
    return result


def candidates(sections, beat, existing=()):
    return _candidates(sections, beat, existing, False)


def performance_candidates(sections, beat, existing=()):
    return _candidates(sections, beat, existing, True)


def isolate(sig,sr,bl):
 # Subtract the median spectrum at the same beat phase across adjacent bars.
 y=np.interp(np.arange(0,len(sig),sr/16000),np.arange(len(sig)),sig)
 y=np.pad(y,(512,512))
 win=np.hanning(1024)
 hop=160
 a=np.fft.rfft(np.lib.stride_tricks.sliding_window_view(y,1024)[::hop]*win)
 mag=abs(a)
 med=np.median(np.stack([np.roll(mag,round(100*bl*j),axis=0) for j in range(-6,7) if j]),axis=0)
 mask=np.maximum(0,1-1.3*med/(mag+1e-8))**2
 mask[:,:12]=0
 w=np.fft.irfft(a*mask)*win
 buf=np.zeros_like(y)
 for i,v in enumerate(w):buf[hop*i:hop*i+1024]+=v
 return buf[512:-512]/(np.max(abs(buf))+1e-7)

from functools import lru_cache

@lru_cache(maxsize=1)
def session():
    import onnxruntime as ort
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[2]))
    model = base/'assets/models/build_voice/silero_vad_v6.onnx'
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 1
    opts.inter_op_num_threads = 1
    return ort.InferenceSession(str(model), opts, providers=['CPUExecutionProvider'])


def evidence(sig, sr, beat, detector):
    if not np.isfinite(sig).all() or np.max(np.abs(sig)) < .001:
        return (0., 0., 0.)
    y = isolate(sig, sr, beat)
    frames = y[:len(y)//512*512].reshape(-1,512).astype('f')
    ctx = np.vstack([np.zeros((1,64),'f'),frames[:-1,-64:]])
    h = np.zeros((1,1,128),'f')
    values = detector.run(None,dict(input=np.c_[ctx,frames],h=h,c=h))[0].flatten()
    return float(values.max()), float((values>.5).sum()*.032), float((values>.8).sum()*.032)


def detect(path, starts, beat, detector=None, long_tails=(), paused=()):
    import soundfile as sf
    if not starts:
        return []
    detector = detector or session()
    result = []
    with sf.SoundFile(path) as f:
        sr = f.samplerate
        # MP3 random seeks can omit decoder context.
        for start in starts:
            pos = round(start*sr)
            analysis_beats = 36 if start in paused else 32  # Include the pause only for Drop detection.
            count = round(analysis_beats*beat*sr)
            if pos+count+round(32*beat*sr) > len(f)+round(.003*sr):
                continue
            offset = max(0, pos-sr)
            f.seek(offset)
            sig = f.read(pos-offset+count, dtype='float32', always_2d=True)[pos-offset:]
            if len(sig) != count:
                continue
            n = round(sr*beat)
            drop = f.read(16*n, dtype='float32', always_2d=True).mean(1)
            if dip_db(drop, sr, beat) != 0.0:
                continue
            if not clear_release(np.r_[sig[-8*n:].mean(1),drop[:8*n]], sr, beat):
                continue
            from .build_classifier import review
            mono = sig.mean(1)
            ev = evidence(mono, sr, beat, detector)
            if start in paused:
                passed = pause_review(sig,sr,beat,detector)
            elif start in long_tails:
                if pos < count:
                    continue
                f.seek(max(0,round((start-32*beat)*sr)))
                head = f.read(count, dtype='float32', always_2d=True)
                passed = long_review(head, sig, sr, beat, ev, detector)
            else:
                passed = review(mono, sr, ev) or masked_voice(sig, sr, beat, ev)
            if passed:
                result.append({'start':start, 'beats':32})
    return result



def repeated_voice_review(vocals, sr, beat, mix_rms, voice_evidence):
    """Review only. Input is a separated vocal stem covering the entire build.
    A vocal loop can be suppressed by beat-median cancellation. Check the
    unmasked stem for 3 repetitions, independently of show cue approval.
    """
    v = np.asarray(vocals)
    if (v.ndim != 1 or not np.isfinite(v).all() or
            not math.isfinite(mix_rms) or mix_rms <= 0 or
            not math.isfinite(beat) or not .15 <= beat <= 1.5 or sr < 8000 or
            abs(len(v)-32*beat*sr) > sr*.003):
        return None
    peak, duration, _ = voice_evidence
    if not (peak >= .70 and duration >= 1.0):
        return None
    rms = float(np.std(v))
    if rms < max(.005, .20*mix_rms):
        return None
    # Repeated synth notes and steady tones alone are insufficient.
    frames = np.array_split(v, 32)
    levels = np.array([np.std(a) for a in frames])
    if (levels > .35*rms).sum() < 20 or np.std(levels) < .065*rms:
        return None
    def corr(a, b):
        n = min(len(a), len(b))
        x = a[:n] - a[:n].mean()
        y = b[:n] - b[:n].mean()
        return float(np.dot(x,y) / max(1e-10, np.linalg.norm(x)*np.linalg.norm(y)))
    for beats in (8, 4, 2):
        chunks = np.array_split(v, 32//beats)
        scores = [corr(a,b) for a,b in zip(chunks, chunks[1:])]
        if sum(s >= .70 for s in scores) >= len(chunks)//2:
            return dict(review_only=True, repeat_beats=beats,
                        correlation=round(max(scores),3),
                        vocal_db=round(20*math.log10(rms/mix_rms),2))
    return None


def build_groups(rows, beat):
    sections = [dict(t0=t, t1=u, type=k, energy=y/100) for t,u,k,y in rows]
    groups = []
    for start in candidates(sections, beat):
        end = start + 32*beat
        parts = [round((u-t)/beat) for t,u,k,y in rows if start <= t < end-.003]
        groups.append(dict(start=start, end=end, beats=32, parts=parts))
    return groups


def scan_marks(path, grid, sections):
    if not grid or grid.get('segments') or not sections:
        return []
    beat = float(grid.get('beat_len') or 0)
    starts = performance_candidates(sections, beat)
    tails = []
    if math.isfinite(beat) and .15 <= beat <= 1.5:
        for i, row in enumerate(sections):
            if row.get('type') != 'build':
                continue
            t,u = float(row['t0']),float(row['t1'])
            if abs(u-t-64*beat) <= .003 and _drop_prefix(sections,i+1,u,beat,True):
                tails.append(u-32*beat)
    paused=build_pause_pairs(sections,beat)
    return detect(path, sorted(set(starts+tails+paused)), beat, long_tails=tails, paused=paused)

def center(sig,sr,ratio=2.):
 mono=sig.mean(1)
 side=(sig[:,0]-sig[:,1])*.5
 win=np.hanning(1024)
 def stft(x):
  return np.fft.rfft(np.lib.stride_tricks.sliding_window_view(np.pad(x,512),1024)[::256]*win)
 a=stft(mono);b=stft(side)
 freq=np.fft.rfftfreq(1024,1/sr)
 mask=np.clip(1-ratio*abs(b)/(abs(a)+1e-7),0,1)**2
 mask[:,(freq<220)|(freq>5400)]=0
 buf=np.zeros(len(sig)+1024)
 for i,y in enumerate(np.fft.irfft(a*mask)*win):buf[i*256:i*256+1024]+=y
 y=buf[512:-512]
 return y/max(np.max(abs(y)),1e-6)

def ratings(x,sr):
 from .build_classifier import classifier
 model,w,b=classifier()
 wave=np.interp(np.arange(0,len(x),sr/16000),np.arange(len(x)),x).astype('f')
 scores,emb=model.run(['output_0','output_1'],{'waveform':wave})
 pool=emb.mean(0)
 return float(pool/max(np.linalg.norm(pool),1e-6)@w+b),float(scores[:,[0,24]].max())

def masked_voice(sig,sr,beat,ev):
 if ev[0]<.70 or ev[1]<1 or sig.shape[1]!=2:return False
 score,peak=ratings(isolate(sig.mean(1),sr,beat),16000)
 if peak<.60 or score<.40:return False
 score,peak=ratings(center(sig,sr,1),sr)
 return peak>=.60 and score>=.45

def long_review(head,tail,sr,beat,ev,detector):
 # Only the final 32 beats of a 64-beat build are eligible.
 if ev[0]<.50 or tail.shape[1]!=2:return False
 x=head.mean(1)
 v=evidence(x,sr,beat,detector)
 if v[0]<.80 or v[1]<3:return False
 if ratings(isolate(x,sr,beat),16000)[1]<.18:return False
 if ratings(x,sr)[0]<.45 or ratings(tail.mean(1),sr)[0]<.45:return False
 score,peak=ratings(isolate(tail.mean(1),sr,beat),16000)
 if score<.50 or peak<.20:return False
 score,peak=ratings(center(tail,sr,1),sr)
 return score>=.50 and peak>=.10

def build_pause_pairs(sections, beat):
    if not math.isfinite(beat) or not .15 <= beat <= 1.5:
        return []
    starts=[]
    for j,(x,y) in enumerate(zip(sections,sections[1:])):
        if x.get('type')!='build' or y.get('type')!='break':
            continue
        t,u,v,w=map(float,(x['t0'],x['t1'],y['t0'],y['t1']))
        if (t>=0 and abs(u-t-32*beat)<=.003 and abs(v-u)<=.001 and
                abs(w-v-4*beat)<=.003 and abs(w-t-36*beat)<=.003 and
                _drop_prefix(sections,j+2,w,beat,True)):
            starts.append(t)
    return starts

def pause_review(sig,sr,beat,detector):
    from .build_classifier import review
    head=sig[:round(32*sr*beat)]
    mono=head.mean(1)
    ev=evidence(mono,sr,beat,detector)
    if review(mono,sr,ev) or masked_voice(head,sr,beat,ev):
        return True
    if ev[0]<.5 or sig.shape[1]!=2:
        return False
    # Require corroboration in both the sung phrase and its approach to the stop.
    for window in [head,sig[-len(head):]]:
        score,peak=ratings(isolate(window.mean(1),sr,beat),16000)
        if score<.50 or peak<.50:return False
    score,peak=ratings(center(head,sr,1),sr)
    return score>=.35 and peak>=.07
