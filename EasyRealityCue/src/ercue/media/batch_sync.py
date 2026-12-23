"""整张码表的 PV 配对。后台只生成建议，所有写入由主窗口一次完成。"""
from collections import defaultdict
from concurrent.futures import CancelledError
from dataclasses import dataclass
from tempfile import TemporaryDirectory
from pathlib import Path
import os
import numpy as np

from . import av_sync, probe


@dataclass(frozen=True)
class Pair:
    index: int
    cid: str
    at: float
    source: float
    duration: float
    score: float


def _unique(pairs, attr):
    groups = defaultdict(list)
    for pair in pairs:
        groups[getattr(pair, attr)].append(pair)
    for key, choices in groups.items():
        choices.sort(key=lambda p: p.score, reverse=True)
        if len(choices) == 1 or choices[1].score < choices[0].score * .85:
            yield choices[0]


def resolve(pairs):
    # 正反两个方向都要求唯一，避免把一个视频同时配给原曲和另一版混音。
    videos = set(_unique(pairs, "cid"))
    return {p.index: p for p in _unique(pairs, "index") if p in videos}


def candidates(songs, videos, progress=None):
    """songs: {index: (path, duration)}，videos: {clip_id: path}。"""
    found, skipped, rejected = [], {}, {}
    total = len(videos) + len(songs) * (1 + len(videos))
    done = 0

    def step(label):
        if progress:
            progress(done, total, label)

    def read(path, video):
        label = ("读取视频原声 " if video else "读取歌曲 ") + os.path.basename(path)
        step(label)
        samples = av_sync._read(path, video, 0, 180 if video else 1800,
                                lambda *_: step(label))
        if len(samples) < 3 * av_sync.RATE or samples.std() < .0001:
            raise ValueError("音轨过短或静音")
        return samples

    with TemporaryDirectory(prefix="ercue_pair_") as path:
        # 每个文件只解码一次。视频样本用临时文件保存，匹配时按需读取。
        ready = {}
        for cid, video in videos.items():
            step("检查视频 " + os.path.basename(video))
            done += 1
            try:
                if not av_sync.audible_video(video, lambda: step("检查视频原声")):
                    rejected[cid] = "无有效原声"
                    continue
                duration = probe.probe(video).duration_sec
                if duration < 3:
                    rejected[cid] = "视频过短或时长未知"
                    continue
                samples = read(video, True)
            except CancelledError:
                raise
            except (OSError, ValueError, IndexError):
                rejected[cid] = "无法读取或原声不足 3 秒"
                continue
            file = Path(path) / ("%d.npy" % len(ready))
            np.save(file, samples)
            ready[cid] = (file, av_sync._features(samples), duration)

        for index, (song_path, length) in songs.items():
            if not ready:
                skipped[index] = "没有可用的有声视频"
                continue
            try:
                song = read(song_path, False)
            except CancelledError:
                raise
            except (OSError, ValueError, IndexError):
                skipped[index] = "歌曲不可读、静音或不在支持时长内"
                done += 1 + len(videos)
                continue
            song_len = len(song) / av_sync.RATE
            if length > 0:
                song_len = min(song_len, length)
            features = av_sync._features(song)
            done += 1 + len(rejected)
            for cid, (file, video_features, duration) in ready.items():
                step("正在配对 " + os.path.basename(song_path))
                done += 1
                clip = np.load(file, mmap_mode="r")
                try:
                    offset, score = av_sync.locate(song, clip, features, video_features)
                except ValueError:
                    continue
                finally:
                    del clip
                at, source = max(0., offset), max(0., -offset)
                usable = min(song_len - at, duration - source)
                if usable >= 3:
                    found.append(Pair(index, cid, at, source, usable, score))
    step("整理配对结果")
    accepted = resolve(found)
    matched = {p.index for p in found}
    for index in songs:
        if index not in accepted:
            skipped.setdefault(index, "候选冲突，需手动选择" if index in matched else "无可靠匹配")
    return accepted, skipped, rejected
