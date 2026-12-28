"""Turn a MIDI file into a clean one-staff score, with repeats folded back into repeat bars."""
import copy
import music21 as m21

MIN_REPEAT = 4  # shortest passage (in bars) worth folding


def melody_line(score):
    """Top notes of the highest-pitched track, as [start, end, midi] in quarter notes."""
    tracks = []
    for part in score.parts:
        notes = [(n.offset, n.offset + n.quarterLength, max(p.midi for p in n.pitches))
                 for n in part.flatten().notes if getattr(n, 'pitches', None) and n.quarterLength]
        if notes:
            tracks.append(notes)
    if not tracks:
        raise ValueError('no notes found in this MIDI file')
    enough = max(map(len, tracks)) / 4  # ignore tiny ornament tracks
    notes = max((t for t in tracks if len(t) >= enough), key=lambda t: sum(n[2] for n in t) / len(t))
    line = []
    for start, end, pitch in sorted(notes, key=lambda n: (n[0], -n[2])):
        if line:
            last = line[-1]
            if start == last[0] or (pitch < last[2] and end <= last[1]):
                continue  # a lower note sounding underneath the melody
            if start - last[1] <= .25 or last[1] > start:
                last[1] = start  # close playing gaps and overlaps
        line.append([start, end, pitch])
    return line


def fold(bars, sigs, lo, hi):
    """Replace back-to-back repeats within bars[lo:hi] with repeat barlines. Return bars to drop."""
    best = None
    for i in range(lo, hi):  # earliest repeat first, then the longest one starting there
        for length in range(MIN_REPEAT, (hi - i) // 2 + 1, 4):  # whole phrases: 4, 8, 12...
            for ending in (0, 1):  # 1 = the last bar differs (1st and 2nd endings)
                same = length - ending
                if (sigs[i:i + same] == sigs[i + length:i + length + same]
                        and any(sigs[i:i + same]) and (not best or same > best[0])):
                    best = same, i, length, ending
        if best:
            break
    if not best:
        return set(), []
    same, i, length, ending = best
    last, second = i + length - 1, i + 2 * length - 1
    if ending and sigs[last] == sigs[second]:
        ending = 0
    bars[i].leftBarline = m21.bar.Repeat(direction='start')
    bars[last].rightBarline = m21.bar.Repeat(direction='end')
    drop = set(range(i + length, i + 2 * length - ending))
    endings = [(bars[last], 1), (bars[second], 2)] if ending else []
    for a, b in ((lo, i), (i + 2 * length, hi)):
        more_drop, more_endings = fold(bars, sigs, a, b)
        drop |= more_drop
        endings += more_endings
    return drop, endings


def load(path):
    source = m21.converter.parse(str(path))
    flat = source.flatten()
    line = m21.stream.Part()
    for kind in (m21.meter.TimeSignature, m21.key.KeySignature, m21.tempo.MetronomeMark):
        seen = set()
        for mark in flat.getElementsByClass(kind):
            if mark.offset not in seen:
                seen.add(mark.offset)
                line.insert(mark.offset, copy.deepcopy(mark))
    cursor = 0
    for start, end, pitch in melody_line(source):
        if start > cursor:
            line.insert(cursor, m21.note.Rest(quarterLength=m21.common.opFrac(start - cursor)))
        note = m21.note.Note(pitch, quarterLength=m21.common.opFrac(end - start))
        line.insert(start, note)
        cursor = end
    part = line.makeNotation()
    bars = list(part.getElementsByClass(m21.stream.Measure))
    sigs = [tuple((n.offset, n.quarterLength, n.pitch.midi if n.isNote else 0)
                  for n in bar.flatten().notesAndRests) for bar in bars]
    sigs = [sig if any(s[2] for s in sig) else () for sig in sigs]
    drop, endings = fold(bars, sigs, 0, len(bars))
    out = m21.stream.Part()
    kept = [bar for i, bar in enumerate(bars) if i not in drop]
    offset = 0
    for number, bar in enumerate(kept, 1):
        bar.number = number
        out.insert(offset, bar)
        offset += bar.barDuration.quarterLength
    for bar, number in endings:
        out.insert(0, m21.spanner.RepeatBracket([bar], number=number))
    score = m21.stream.Score()
    score.insert(0, out)
    return score
