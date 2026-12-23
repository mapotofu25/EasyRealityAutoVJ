"""用视频原声定位歌曲中的同一段，不修改素材或码表。"""
from dataclasses import dataclass
import math
import av
import numpy as np

RATE = 8000
HOP = 160


def _samples(container, audio):
    resampler = av.AudioResampler(format="fltp", layout="mono", rate=RATE)
    for frame in container.decode(audio):
        for chunk in resampler.resample(frame):
            yield chunk.to_ndarray().ravel()
    for chunk in resampler.resample(None):
        yield chunk.to_ndarray().ravel()


def audible_video(path, cancelled=lambda: False):
    """必须能解出视频及非静音音频。排除封面图、空流和低电平底噪。"""
    with av.open(path, metadata_errors="replace") as c:
        if not c.streams.video or not c.streams.audio:
            return False
        video = c.streams.video[0]
        if video.disposition & av.stream.Disposition.attached_pic:
            return False
        if next(c.decode(video), None) is None:
            return False
    with av.open(path, metadata_errors="replace") as c:
        count = 0
        for block in _samples(c, c.streams.audio[0]):
            if cancelled():
                return False
            if len(block) and block.std() > .001:
                count += len(block)
                if count >= RATE * .08:
                    return True
    return False


def _read(path, video, start, limit, progress):
    with av.open(path, metadata_errors="replace") as c:
        if not c.streams.audio:
            raise ValueError("文件没有可读取的音轨。")
        audio = c.streams.audio[0]
        offset = 0
        if video:
            v = c.streams.video[0]
            offset = round(RATE * (float((audio.start_time or 0) * audio.time_base)
                                   - float((v.start_time or 0) * v.time_base)))
        duration = (c.duration or 0) / av.time_base
        if not video and duration > 1800:
            raise ValueError("当前支持 30 分钟以内的歌曲。")
        first = round(start * RATE)
        last = round((start + limit) * RATE)
        blocks = []
        if offset > first:
            blocks.append(np.zeros(min(offset, last) - first, np.float32))
        for i, block in enumerate(_samples(c, audio)):
            if progress and i % 50 == 0:
                frac = min(1, max(0, offset) / max(1, min(duration * RATE or last, last)))
                progress((50 if video else 0) + 40 * frac, 100, "分析视频原声" if video else "分析歌曲")
            end = offset + len(block)
            if end > first:
                blocks.append(block[max(0, first-offset):last-offset])
            offset = end
            if offset >= last:
                break
        if not blocks:
            raise ValueError("选中范围没有可用的音频。")
        return np.concatenate(blocks)


def _features(x):
    # 每 20 ms 取一帧，用各频段随时间的变化降低音量、均衡和压缩的影响。
    frames = np.lib.stride_tricks.sliding_window_view(x, 2 * HOP)[::HOP]
    window = np.hanning(2 * HOP).astype(np.float32)
    result = []
    for i in range(0, len(frames), 2048):
        spec = np.abs(np.fft.rfft(frames[i:i+2048] * window)) ** 2
        bands = np.add.reduceat(spec, [2, 5, 9, 15, 24, 36, 52, 74, 100, 130], axis=1)
        result.append(bands)
    energy = np.concatenate(result)
    log = np.log(energy + max(float(energy.mean()) * .001, 1e-10))
    delta = log[3:] - log[:-3]
    return delta / np.maximum(1., np.linalg.norm(delta, axis=1, keepdims=True))


def _corr(a, b):
    length = len(a) + len(b) - 1
    n = 1 << (length-1).bit_length()
    return np.fft.irfft(np.fft.rfft(a, n) * np.fft.rfft(b[::-1], n), n)[:length]


def locate(song, clip, song_features=None, clip_features=None):
    if min(len(song), len(clip)) < 3 * RATE:
        raise ValueError("至少需要 3 秒可匹配的歌曲和视频原声。")
    a = song_features if song_features is not None else _features(song)
    b = clip_features if clip_features is not None else _features(clip)
    dot = sum(_corr(x, y) for x, y in zip(a.T, b.T))
    lags = np.arange(len(dot)) - len(b) + 1
    left = np.maximum(0, lags)
    right = np.minimum(len(a), lags + len(b))
    overlap = right - left
    def power(x):
        return np.r_[0., np.cumsum((x*x).sum(axis=1), dtype=float)]
    sa, sb = power(a), power(b)
    ea = sa[right] - sa[left]
    eb = sb[right-lags] - sb[left-lags]
    need = max(140, min(len(a), len(b)) * .35)
    valid = (overlap >= need) & (ea > 80) & (eb > 80)
    score = np.where(valid, dot / np.sqrt(np.maximum(ea*eb, 1)), 0.)
    # 相同相似度下，长段证据比短暂重合更可靠。
    score *= np.sqrt(overlap / min(len(a), len(b)))
    peak = int(np.argmax(score))
    best = float(score[peak])
    runner = float(score[np.abs(lags-lags[peak]) > 10].max(initial=0))
    if best < .32:
        raise ValueError("未找到可靠的匹配。请检查歌曲版本或选择更长的片段。")

    # 相似的鼓点可能出现多次。在不同位置比对原声，避免按第一个强拍误对齐。
    def refine(index):
        lag = int(lags[index]) * HOP
        margin = 2 * HOP
        begin = max(0, -lag) + margin
        stop = min(len(clip), len(song)-lag-margin)
        size = min(10 * RATE, (stop-begin)//3)
        strengths, offsets = [], []
        for pos in np.linspace(begin, stop-size, 7 if runner > best * .88 else 3, dtype=int):
            x = song[pos+lag-margin:pos+lag+size+margin]
            y = clip[pos:pos+size]
            fine = np.abs(_corr(x, y)[size-1:size+2*margin])
            norm = math.sqrt(float(x @ x) * float(y @ y))
            strengths.append(float(fine.max()) / max(norm, 1e-8))
            offsets.append(int(np.argmax(fine))-margin)
        strength = float(np.quantile(strengths, .25))
        if strength > .12:
            lag += int(np.median(offsets))
        return lag / RATE, strength

    offset, quality = refine(peak)
    if runner > best * .88:
        candidates = score.copy()
        candidates[np.abs(lags-lags[peak]) <= 10] = 0
        for _ in range(6):
            k = int(np.argmax(candidates))
            if candidates[k] <= best * .88:
                break
            if quality < .24 or refine(k)[1] > quality * .8:
                raise ValueError("有多个相似位置，无法确定同步点。请选取包含不同旋律的片段。")
            candidates[np.abs(lags-lags[k]) <= 10] = 0
        if candidates.max() > best * .88:
            raise ValueError("重复段落过多，无法确定同步点。")
    return offset, min(1., best)


@dataclass(frozen=True)
class Proposal:
    at: float
    end: float | None
    source: float
    score: float


def match(song_path, video_path, item, progress=None):
    start = item.src_in_sec or 0.
    span = min(180., (item.end_sec-item.at_sec)*item.speed if item.end_sec is not None else 180.)
    if item.src_out_sec is not None:
        span = min(span, item.src_out_sec-start)
    if span < 3:
        raise ValueError("请选用至少 3 秒的视频原声。")
    song = _read(song_path, False, 0, 1800, progress)
    clip = _read(video_path, True, start, span, progress)
    if progress:
        progress(92, 100, "比对音轨")
    offset, score = locate(song, clip)
    if progress:
        progress(100, 100, "完成")
    at = max(0., offset)
    source = start + max(0., -offset)
    end = None if item.end_sec is None else at + item.end_sec - item.at_sec - (source-start)/item.speed
    return Proposal(at, end, source, score)
