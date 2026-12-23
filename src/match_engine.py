# -*- coding: utf-8 -*-
"""素材匹配引擎：**图层角色 × 动态档 × 能量** → 挑素材。

★★ 2026-10-30 用户「大砍刀」后，本模块**没有曲风了**：
  删掉了曲风→画面标签映射表（33 个精调条目 + 138 个兜底条目）、别名归一、
  以及"按曲风 tag 命中打分"的主选材通道 —— 曲风识别模型（audio_genre）、
  discogs 曲风表、曲风映射编辑器一并删除。

现在选材只剩三条硬判据（全部来自确定性检测，见 `tags_def`）：
  ① **角色**：仅视频，素材在某图层角色下有勾选（`m.roles[role]`），且未被"排除自动匹配"；
  ② **动态档**：低 / 中 / 高（+ 频闪），按当前能量或段落档位过滤/前置；
  ③ **能量**：按 `sections.TIER_LO/TIER_HI` 分档，低/中/高动态逐级匹配。
候选用完再逐级兜底（同角色可用视频），无合格视频时返回空表。
"""

import random

import sections
from auto_pool import is_auto_candidate
from tags_def import DYNAMIC_HIGH, DYNAMIC_LOW, DYNAMIC_MID, DYNAMIC_FLICKER

# ★★★ 2026-11-06：**直接引用 `sections` 的常量**，不再各存一份。
#   之前这里硬编码 0.40/0.75、`sections` 已经调到 0.35/0.72 ⇒ 库里标成 high 的段
#   （e=0.73）在选材这边按"中动态"处理，档位和显示对不上。
TIER_LO = sections.TIER_LO      # 与 `sections.TIER_LO`、`engine._energy_tier_switch` 同一套
TIER_HI = sections.TIER_HI      # 与 `sections.TIER_HI` 一致


def _tags(m):
    try:
        ts = set(m.all_tags())
    except Exception:                                          # noqa: BLE001
        return set()
    return ts


def _is_hi(ts):
    return DYNAMIC_HIGH in ts


#: 每档的"目标动态分"（`tagger.dynamic_score` 的刻度：<0.35 低 / 0.35~0.72 中 / ≥0.72 高）
_TIER_ANCHOR = {"low": 0.20, "mid": 0.55, "high": 0.85}


def score_of(m, tags=None):
    """素材的**动态分**（0~1）；没打过分时按三档给一个代理值。

    ★ 老素材库只存了三档（`clip_tags`），没有帧差 ⇒ 没有精确分。这时不能让它们
      一律按 0.5 排（会把整批老素材挤到中间、看着像"分数功能没生效"）。
      按档位中点取代理值：低 0.20 / 中 0.55 / 高 0.85。
      跑一次「扫描素材」就会写真实的 `clip_score`，代理值自动让位。
    """
    s = getattr(m, "score", None)
    if isinstance(s, (int, float)):
        return max(0.0, min(1.0, float(s)))
    tg = _tags(m) if tags is None else tags
    if DYNAMIC_HIGH in tg:
        return 0.85
    if DYNAMIC_MID in tg:
        return 0.55
    if DYNAMIC_LOW in tg:
        return 0.20
    return 0.5


def _by_score(group, target, jitter=0.15, exclude_paths=(), flash_bonus=0., facts=None):
    """组内按「动态分离目标多近」排序，带随机抖动。

    ★ 2026-10-30 用户：「给素材也打分…roll 素材池时优先挑选贴近的数字」。
      只在这个**档位组内部**调整顺序 —— 档位（低/中/高）仍然一票否决，
      分数只决定"同一档里先挑谁"。
    抖动 `jitter` 是必须的：没有它，同一批里分数最接近的几首会被**每次都选中**，
    换池就变成"永远那几个"。0.15 相当于"差 0.15 分以内的素材视为并列，随机"。
    没打分的素材按 0.5（中性）参与，不会因为缺数据被系统性排到最后。
    """
    if not group:
        return group

    def rank(m):
        if facts is not None:
            score, flash = facts[id(m)]
        else:
            score = score_of(m)
            flash = flash_bonus and DYNAMIC_FLICKER in _tags(m)
        return (str(m.path) in exclude_paths,
                abs(score - target) + random.random() * jitter - (flash_bonus if flash else 0.))
    return sorted(group, key=rank)


def rotation_batch(clip, played):
    """Unplayed first, then older half-library batches, reordered for the music."""
    order = played.get(clip.path, 0)
    return 0 if not order else 1 + 2 * (order - 1) // max(2, len(played))


def _motion_preference(tags, tier, prefer_flash):
    if tier == "high":
        if DYNAMIC_HIGH in tags:
            return 0 if not prefer_flash or DYNAMIC_FLICKER in tags else 1
        return 2 if DYNAMIC_MID in tags else 3
    wanted, alternate = ((DYNAMIC_LOW, DYNAMIC_MID) if tier == "low"
                         else (DYNAMIC_MID, DYNAMIC_LOW))
    if wanted in tags:
        return 0
    if alternate in tags:
        return 1
    return 3 if DYNAMIC_HIGH in tags else 2


def section_choices(clips, played, tier, energy, prefer_flash=False):
    """Use the same shortlist for decoder warm-up and the actual boundary.

    Keep full cycles, but never let a random exploration slot or warmed
    fallback displace a better match in the same rotation batch.
    """
    if not clips:
        return []
    if tier not in ("low", "mid", "high"):
        tier = "high" if energy >= TIER_HI else ("low" if energy < TIER_LO else "mid")
    ranks = [(rotation_batch(c, played), _motion_preference(_tags(c), tier, prefer_flash))
             for c in clips]
    best = min(ranks)
    return [c for c, rank in zip(clips, ranks) if rank == best]


def match_clips(energy, library, role="bg", n=8, tier=None, exclude_paths=None,
                is_available=None, allow_flash=True, prefer_flash=False, candidate_cache=None,
                played=None, manual_build=False, dip=False):
    """从素材库挑素材（按动态档 + 能量，不再看曲风）。

    :param played: 自动层实播序号。提供时，先照顾未播和久未播的素材，动态档只影响顺序。
    :param n: 最多返回几个；``None``/``<=0`` = 返回该档全部候选。
    :param exclude_paths: 刚进过池/刚播过的素材路径；优先避开，数量不够时才回填。
    :param is_available: 后台文件可用性快照；缺失项连兜底也不能回填。
    :param allow_flash: 该段是否允许频闪素材。build 传 False；
        其余段（含旧库）传 True。
    :param prefer_flash: drop 段传 True：高动态里先排频闪，再排非频闪；
        False 时频闪/非频闪按动态分一起排。
    """
    # The caller invalidates this cache on library or availability changes.
    cands = candidate_cache.get(role) if candidate_cache is not None else None
    if cands is None:
        cands = [m for m in library.values() if is_auto_candidate(m, role, is_available)]
        if candidate_cache is not None:
            candidate_cache[role] = cands
    if not cands:
        return []
    _ex = {str(p) for p in (exclude_paths or ()) if p}

    eff = tier if tier in ("low", "mid", "high") else (
        "high" if energy >= TIER_HI else ("low" if energy < TIER_LO else "mid"))

    # ★ 2026-10-30：目标动态分 = 档位锚点与实测能量的加权（能量越接近哪档就越往那档靠）
    _anchor = _TIER_ANCHOR.get(eff, 0.55)
    try:
        _e = max(0.0, min(1.0, float(energy)))
    except (TypeError, ValueError):
        _e = 0.5
    target = 0.6 * _anchor + 0.4 * _e

    # Reuse normalized tags in this library revision, including the flash filter.
    key = ("tags", role)
    tagged = candidate_cache.get(key) if candidate_cache is not None else None
    if tagged is None:
        tagged = [(m, _tags(m)) for m in cands]
        if candidate_cache is not None:
            candidate_cache[key] = tagged
    # Same revision as the role/tag snapshot. Never cache random jitter,
    # current energy, user exclusions, play history or the winner.
    facts = None
    if candidate_cache is not None:
        facts_key = ("score_and_flash", role)
        facts = candidate_cache.get(facts_key)
        if facts is None:
            facts = {id(m): (score_of(m, tags), DYNAMIC_FLICKER in tags) for m, tags in tagged}
            candidate_cache[facts_key] = facts
    if dip and role == "fg":
        # Filter before rotation so even its exploration slot stays low-motion.
        # If no such clip is available, keep the existing non-flashing fallback.
        low = [(m, tags) for m, tags in tagged
               if DYNAMIC_LOW in tags and DYNAMIC_FLICKER not in tags]
        if low:
            tagged = low
            cands = [m for m, _ in low]
            eff, target = "low", _TIER_ANCHOR["low"]
        allow_flash = False
    elif manual_build:
        eff, target = "mid", .5
        # Constrain both the ranked picks and the exploration slot before rotation.
        clean = [(m, tags) for m, tags in tagged if DYNAMIC_FLICKER not in tags]
        tagged = ([pair for pair in clean if DYNAMIC_MID in pair[1]]
                  or [pair for pair in clean if DYNAMIC_LOW in pair[1]]
                  or clean)
        cands = [m for m, _ in tagged]
        allow_flash = False
    allow_flash = allow_flash and eff == "high" and _e >= TIER_HI
    if eff == "high":
        # Partition once. List membership here used to compare every clip
        # against all high-energy clips on the section boundary.
        hi, rest, flash, nonflash = [], [], [], []
        for m, tags in tagged:
            flickers = DYNAMIC_FLICKER in tags
            if flickers and not allow_flash:
                continue
            if not _is_hi(tags):
                rest.append(m)
            elif prefer_flash and allow_flash:
                (flash if flickers else nonflash).append(m)
            else:
                hi.append(m)
        if allow_flash and prefer_flash:
            picked = (_by_score(flash, target, exclude_paths=_ex, facts=facts)
                      + _by_score(nonflash, target, exclude_paths=_ex, facts=facts)
                      + _by_score(rest, target, exclude_paths=_ex, facts=facts))
        else:
            # Above 85, gently bias only same-tier ties. Drop has its own priority.
            bonus = .04 if allow_flash and _e >= .85 else 0.
            picked = (_by_score(hi, target, exclude_paths=_ex, facts=facts, flash_bonus=bonus)
                      + _by_score(rest, target, exclude_paths=_ex, facts=facts))
    elif eff == "low":
        # 缓和段：低动态优先 → 中动态兜底 → 全池（**绝不主动选高动态/频闪**）
        lo, mid = [], []
        for m, tags in tagged:
            if DYNAMIC_LOW in tags:
                lo.append(m)
            if DYNAMIC_MID in tags:
                mid.append(m)
        picked = (_by_score(lo, target, exclude_paths=_ex, facts=facts)
                  + _by_score(mid, target, exclude_paths=_ex, facts=facts))
        if not picked:
            picked = _by_score(cands, target, exclude_paths=_ex, facts=facts)
    else:
        mid, lo, rest = [], [], []
        for m, tags in tagged:
            if DYNAMIC_MID in tags:
                mid.append(m)
            if DYNAMIC_LOW in tags:
                lo.append(m)
            if not _is_hi(tags) and DYNAMIC_MID not in tags and DYNAMIC_LOW not in tags:
                rest.append(m)
        picked = (_by_score(mid, target, exclude_paths=_ex, facts=facts)
                  + _by_score(lo, target, exclude_paths=_ex, facts=facts)
                  + _by_score(rest, target, exclude_paths=_ex, facts=facts))
        if not picked:
            picked = _by_score(cands, target, exclude_paths=_ex, facts=facts)

    # 禁闪是硬限制，低/中动态分支的全池兜底也不能突破它。
    if not allow_flash or played is not None:
        eligible = {m.path: m for m, tags in tagged
                    if allow_flash or DYNAMIC_FLICKER not in tags}
        ranked = {m.path: m for m in picked if m.path in eligible}
        if played is not None:
            # 低/中档旧逻辑会整个丢掉某些动态档。补在末尾，保留首选组内顺序。
            ranked.update(eligible)
            picked = list(ranked.values())
            # Keep the first three seats in the requested tier when possible.
            # Reserve one for the oldest batch so a long fixed tier cannot starve clips.
            preferred = {"low": DYNAMIC_LOW, "mid": DYNAMIC_MID, "high": DYNAMIC_HIGH}[eff]
            same = {m.path for m, tags in tagged if preferred in tags}
            picked.sort(key=lambda m: rotation_batch(m, played))
            if played and n and 1 < int(n) < len(picked):
                count = int(n)
                primary = [m for m in picked if m.path in same][:count-1]
                if len(primary) == count-1:
                    keys = {m.path for m in primary}
                    rest = [m for m in picked if m.path not in keys]
                    first = rotation_batch(rest[0], played)
                    options = []
                    for m in rest:
                        if rotation_batch(m, played) != first:
                            break
                        if m.path not in _ex:
                            options.append(m)
                    # A same-tier option may be anywhere in the oldest batch.
                    pool = [m for m in options if m.path in same] or options
                    picked = primary + [random.choice(pool) if pool else rest[0]]
        else:
            picked = list(ranked.values())

    if n is None or int(n) <= 0:
        return picked
    return picked[:int(n)]
