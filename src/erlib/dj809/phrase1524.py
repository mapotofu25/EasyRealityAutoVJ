def align_phrases(grid, sections):
    """Change eight-beat grouping only after sustained bar-phase agreement."""
    if grid.get('segments') or grid.get('anchors') or grid.get('flip'):
        return grid
    beat = grid['beat_len']
    origin = grid['anchor']
    runs = []
    for row in sections[1:]:
        t = row['t0']
        length = (row['t1'] - t) / beat
        if length < 7.99 or row['type'] == 'break':
            continue
        index = (t - origin) / beat
        phase = round(index) % 8
        if abs(index-round(index)) > .01 or phase not in (0, 4):
            continue
        if not runs or runs[-1][0] != phase:
            runs.append([phase, t, 0, 0])
        runs[-1][2] += 1
        runs[-1][3] += length
    current = 0
    anchors = [origin]
    for pos, (phase, start, count, span) in enumerate(runs):
        if phase == current or count < 4 or span < 95.99:
            continue
        if pos == 0:
            anchors[0] = (origin + 4 * beat) % (8 * beat)
        elif start > anchors[-1]:
            anchors.append(start)
        else:
            continue
        current = phase
    if anchors == [origin]:
        return grid
    out = dict(grid, anchor=anchors[0], phrase_base_anchor=origin)
    if len(anchors) > 1:
        out['anchors'] = anchors
    return out
