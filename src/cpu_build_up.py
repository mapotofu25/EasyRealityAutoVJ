"""CPU fallback for local canvases. Coordinate maps are capped at 640 x 360."""
from functools import lru_cache
import logging
import math

import cv2
import numpy as np


@lru_cache(maxsize=4)
def _grid(w, h):
    y, x = np.indices((h, w), dtype=np.float32)
    x = (x+.5)/w-.5
    y = (y+.5)/h-.5
    return x, y, np.hypot(x*1.77778, y), np.arctan2(y, x*1.77778)


def transform(src, plan):
    mode, beat, e, hit, roll, gate, phase = plan
    h, w = src.shape[:2]
    x, y, r, theta = _grid(w, h)
    strength = min(1., beat/2.)
    power = e*(.72+.28*roll)
    def remap(u, v):
        return cv2.remap(src, ((u+.5)*w-.5).astype(np.float32),
                         ((v+.5)*h-.5).astype(np.float32), cv2.INTER_LINEAR,
                         borderMode=cv2.BORDER_REFLECT)
    def rotate(angle, zoom):
        c, s = np.cos(angle)/zoom, np.sin(angle)/zoom
        return remap(x*c+y*s/1.77778, y*c-x*s*1.77778)
    if mode == 1:
        z = 1.+.07*hit+.17*e+.24*e*hit
        out = rotate(.15*e*math.sin(phase*.95), z)
        for i in range(3):
            age = (phase*.35+i/3.)%1.
            scale = 2.**(age*3.65-2.42)
            copy = cv2.warpAffine(src, cv2.getRotationMatrix2D((w/2,h/2), 0, scale), (w,h))
            glow = cv2.subtract(copy, (95,95,95,0))
            cv2.addWeighted(out, 1., glow, e*(.55+.45*roll)*math.sin(math.pi*age), 0., dst=out)
    elif mode == 2:
        z = 1.+.32*power*hit+.042*(.5+.5*math.cos(beat*math.tau))+.06*e
        out = remap(x/z, y/z)
        cv2.convertScaleAbs(out, dst=out, alpha=1.+.24*hit)
    elif mode == 3:
        k = (.012+.027*hit+.023*roll)*e
        out = remap(x/(1.+2*k)+k*math.sin(phase*19.7),
                    y/(1.+2*k)+k*math.cos(phase*23.4))
    elif mode == 4:
        out = cv2.GaussianBlur(src,(0,0),max(.1,h*.019*e*(1.+.3*hit)))
        cv2.convertScaleAbs(out, dst=out, alpha=1.+.9*e*e)
    elif mode == 5:
        d = round(w*e*(.012+.055*hit+.025*roll))
        out = src.copy()
        out[:,:,2] = np.roll(src[:,:,2],-d,axis=1)
        out[:,:,0] = np.roll(src[:,:,0],d,axis=1)
    elif mode == 6:
        k = 6 if roll < .85 else 8
        q = math.tau/k
        angle = np.abs((theta+phase*.18+q*.5)%q-q*.5)+phase*.14
        out = remap(np.cos(angle)*.5625*r*(1.+.4*hit), np.sin(angle)*r*(1.+.4*hit))
        strength *= min(1.,e/.64)
    elif mode == 7:
        out = rotate((1.25*math.sin(phase*.46)+.4*hit)*np.exp(-2*r)*e*3.+.12*phase*e,
                     1.+.3*e*hit)
    elif mode == 8:
        scale = max(.035,power*power*2.6)
        small = cv2.resize(src,(max(1,round(64/scale)),max(1,round(36/scale))))
        out = cv2.resize(small,(w,h),interpolation=cv2.INTER_NEAREST)
    elif mode == 9:
        row = np.floor((y+.5)*24.)
        off = (np.sin(row*37.27+math.floor(phase*4)*21.1)*1731.8)%1.-.5
        out = remap(x+off*e*e*(.24+.46*hit), y)
    elif mode == 10:
        k = 1.+4.*min(1.,e)+.45*hit*e
        out = remap(x*k,y*k)
    else:
        return src
    return cv2.addWeighted(src,1.-strength,out,strength*(.42+.58*gate),0.)


def apply(image, plan):
    if not plan or image is None or image.isNull() or image.depth()!=32:
        return image
    try:
        w, h = image.width(), image.height()
        view = np.ndarray((h,w,4), np.uint8, buffer=image.bits(),
                          strides=(image.bytesPerLine(),4,1))
        scale = min(1.,640/w,360/h)
        size = (max(1,round(w*scale)),max(1,round(h*scale)))
        small = cv2.resize(view,size) if scale<1 else view
        out = transform(small,plan)
        if scale<1:
            out = cv2.resize(out,(w,h))
        np.minimum(out[:,:,:3],view[:,:,3:4],out=view[:,:,:3])
    except (ValueError, TypeError, cv2.error, BufferError):
        logging.getLogger(__name__).warning("Build Up CPU effect skipped", exc_info=True)
    return image


def filtered(image, plan):
    """Do not mutate the player's shared QImage, including on a transition."""
    from PySide6.QtGui import QImage
    if image is None or image.isNull():
        return image
    fmt = QImage.Format_ARGB32_Premultiplied
    out = image.copy() if image.format() == fmt else image.convertToFormat(fmt)
    if plan[0] == 11:
        view = np.ndarray((out.height(), out.width(), 4), np.uint8, buffer=out.bits(),
                          strides=(out.bytesPerLine(), 4, 1))
        white = cv2.cvtColor(view[:, :, 3], cv2.COLOR_GRAY2BGRA)
        white[:, :, 3] = view[:, :, 3]
        cv2.addWeighted(view, 1.-plan[2], white, plan[2], 0., dst=view)
        return out
    return apply(out, plan)
