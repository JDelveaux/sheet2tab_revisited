"""Sheet2Tab: MusicXML to harmonica tab. Notation: n blow, (n) draw, * slide in."""
import copy, io, re, sys, zipfile
from collections import defaultdict, namedtuple
from pathlib import Path
import music21 as m21

import midi

KEYS = ['C', 'Db', 'D', 'Eb', 'E', 'F', 'F#', 'G', 'Ab', 'A', 'Bb', 'B']
STYLES = ['Rhythm + tab', 'Notes + tab']
EXTS = ('.mxl', '.musicxml', '.xml', '.mid', '.midi')
DIATONIC = ("1 (1') (1) 1o 2 (2'') (2') 3 (3''') (3'') (3') (3) 4 (4') (4) 4o 5 (5) 5o 6 (6') "
            "(6) 6o (7) 7 (7o) (8) 8' 8 (9) 9' 9 (9o) (10) 10'' 10' 10 (10o)").split()
DYNAMICS = {'f': .4, 'ff': .7, 'fff': 1, 'ffff': 1}
SFZ = {'sf', 'sfz', 'sffz', 'sfp', 'sfpp', 'fz', 'rf', 'rfz'}
BARS = {'double', 'final', 'heavy', 'light-heavy', 'heavy-light', 'heavy-heavy'}

# Cost of a breath change, a slide change (same breath), and each hole moved
STYLE_PRESETS = {'Fewest slide changes': (2, 7, 1), 'Fewest breath changes': (7, 2, 1),
                 'Balanced': (1, 1.5, 1), 'Least hole movement': (1, 1.5, 4)}
Option = namedtuple('Option', 'tab hole draw slide')
RULES_FILE = Path(__file__).with_name('sheet2tab_rules.py')
STARTER_RULES = '''# Your own tab rules. Every function whose name starts with rule_ is used.
# a, b: the fingering of one note and the next (.tab .hole .draw .slide)
# prev, note: dicts with 'ps' (pitch), 'dur' (beats), 'bar' (0 = first), 'power' (0 to 1)
# Return extra effort: positive avoids the move, negative favors it, 0 ignores it.

def rule_avoid_big_jumps(a, b, prev, note):
    return 5 if abs(a.hole - b.hole) > 3 else 0
'''


def load_rules():
    import runpy
    return [f for name, f in runpy.run_path(str(RULES_FILE)).items()
            if name.startswith('rule_') and callable(f)]


def harmonica(kind, key, octave=None):
    """{pitch: [(tab, hole, draw, slide), ...]}, preferred option first."""
    octave = octave or (3 if key in KEYS[7:] else 4)
    start = m21.pitch.Pitch(f"{key.replace('b', '-')}{octave}").ps
    if kind == 'Diatonic':
        return {start + i: [(tab, None, None, False)] for i, tab in enumerate(DIATONIC)}
    table = defaultdict(list)
    for h in range(12):
        # semitones for blow, blow+slide, draw, draw+slide; repeats every 4 holes
        steps = ((0, 1, 2, 3), (4, 5, 5, 6), (7, 8, 9, 10), (12, 13, 11, 12))[h % 4]
        for i, step in enumerate(steps):
            draw, slide = i > 1, i % 2 == 1
            tab = (f'({h + 1})' if draw else f'{h + 1}') + '*' * slide
            table[start + step + 12 * (h // 4)].append(Option(tab, h + 1, draw, slide))
    return dict(table)


def read(path, notes_view):
    """First staff, first voice, top notes -> (clean score, notes needing tab)."""
    is_midi = Path(path).suffix.lower() in ('.mid', '.midi')
    source = midi.load(path) if is_midi else m21.converter.parse(str(path))
    parts = source.getElementsByClass(m21.stream.Part)
    if not parts:
        raise ValueError('no staff found')
    staff, part, targets = parts[0], m21.stream.Part(id='tab'), []
    part.partName = part.partAbbreviation = ''
    cursor, bar_len, bpm, dynamic, last = 0.0, 4.0, None, None, None

    for bar, src in enumerate(staff.getElementsByClass(m21.stream.Measure)):
        voices = list(src.voices)
        if len(voices) > 1:
            keep = next((v for v in voices if str(v.id) == '1'), voices[0])
            for v in voices:
                if v is not keep:
                    src.remove(v)
        flat = src.flatten()
        out = m21.stream.Measure(number=src.number)
        if src.numberSuffix:
            out.numberSuffix = src.numberSuffix
        if src.paddingLeft:
            out.paddingLeft = src.paddingLeft

        time = src.timeSignature
        if bar == 0:
            time = (time or next(iter(staff.recurse().getElementsByClass(m21.meter.TimeSignature)), None)
                    or m21.meter.TimeSignature('4/4'))
            out.insert(0, m21.clef.TrebleClef() if notes_view else m21.clef.PercussionClef())
        if time:
            bar_len = time.barDuration.quarterLength
            out.insert(0, copy.deepcopy(time))
        if notes_view and src.keySignature:
            out.insert(0, copy.deepcopy(src.keySignature))
        if src.leftBarline:
            out.leftBarline = copy.deepcopy(src.leftBarline)
        if src.rightBarline:
            out.rightBarline = copy.deepcopy(src.rightBarline)
        if last and isinstance(src.leftBarline, m21.bar.Repeat):
            last['brk'] = True

        bpm = next((t.getQuarterBPM() for t in flat.getElementsByClass(m21.tempo.MetronomeMark)
                    if t.getQuarterBPM()), bpm)
        for t in flat.getElementsByClass(m21.tempo.MetronomeMark):
            if t.getQuarterBPM():
                out.insert(t.offset, copy.deepcopy(t) if t.number else
                           m21.tempo.MetronomeMark(number=t.getQuarterBPM(), referent=1.0))
        for mark in flat.getElementsByClass(m21.repeat.RepeatExpression):
            out.insert(mark.offset, copy.deepcopy(mark))
        marks = sorted(((d.offset, d.value) for d in flat.getElementsByClass(m21.dynamics.Dynamic)),
                       key=lambda d: d[0])
        end = 0.0
        for el in flat.notesAndRests:
            if isinstance(el, m21.harmony.Harmony) or el.duration.isGrace or not el.quarterLength:
                continue
            offset, length, here = float(el.offset), float(el.quarterLength), None
            while marks and marks[0][0] <= offset + 1e-6:
                when, dynamic = marks.pop(0)
                if abs(when - offset) < 1e-6:
                    here = dynamic
            end = max(end, offset + length)
            pitch = None if el.isRest else max(el.pitches, key=lambda p: p.ps)
            if pitch is None:
                new = m21.note.Rest()
            elif notes_view:
                new = m21.note.Note()
                new.pitch = copy.deepcopy(pitch)
            else:
                new = m21.note.Unpitched()
            new.duration = copy.deepcopy(el.duration)
            out.insert(offset, new)
            if pitch is None:
                continue
            if el.tie:
                new.tie = copy.deepcopy(el.tie)
                if el.tie.type in ('stop', 'continue'):
                    if last and last['ps'] == pitch.ps:
                        last['dur'] += length
                    continue
            accent = 0
            for a in el.articulations:
                if isinstance(a, m21.articulations.StrongAccent):
                    accent = 1
                elif isinstance(a, m21.articulations.Accent):
                    accent = max(accent, .6)
            if here in SFZ:
                accent = 1
            last = dict(el=new, ps=pitch.ps, on=cursor + offset, dur=length, bpm=bpm or 100, bar=bar,
                        bar_on=cursor, brk=False, power=max(accent, DYNAMICS.get(dynamic, 0)))
            targets.append(last)
        right = src.rightBarline
        if last and right and (isinstance(right, m21.bar.Repeat) or right.type in BARS):
            last['brk'] = True
        cursor += end if src.paddingLeft else max(bar_len, end)
        part.append(out)

    if not part:
        raise ValueError('no measures found')
    old = list(staff.getElementsByClass(m21.stream.Measure))
    new = list(part.getElementsByClass(m21.stream.Measure))
    for ending in staff.getElementsByClass(m21.spanner.RepeatBracket):
        bars = [new[i] for i, m in enumerate(old) if m in ending]
        if bars:
            part.insert(0, m21.spanner.RepeatBracket(bars, number=ending.number))
    if notes_view:
        part.makeAccidentals(inPlace=True, overrideStatus=True)
    score = m21.stream.Score()
    score.metadata = m21.metadata.Metadata(title=Path(path).stem)
    score.metadata.composer = ' '
    score.insert(0, part)
    return score, targets


def move_cost(a, b, p, n, weights, rules):
    """Cost of option a on note p followed by option b on note n."""
    breath, slide, hole = weights
    if a[1] is None:
        return 0
    seconds = (n['on'] - p['on']) * 60 / p['bpm']
    speed = next((m for limit, m in ((.2, 1.6), (.35, 1.25), (.6, 1), (1, .7))
                  if seconds <= limit + 1e-9), .5)
    rest = (n['on'] - p['on'] - p['dur']) * 60 / p['bpm'] >= .2 - 1e-9
    air, travel = (.3, .7) if rest else (1, 1)
    holes = abs(a[1] - b[1])
    cost = (holes + max(0, holes - 3) * .5) * hole * speed * travel
    if a[2] != b[2]:
        cost += (breath + .3 * slide / 7 * (a[3] != b[3])) * speed * air
    elif a[3] != b[3]:
        cost += slide * speed * air
    if p['ps'] == n['ps'] and a[0] != b[0]:
        cost += 4
    power = min(1, p['power'] + .25 * (p['dur'] >= 2 - 1e-9))
    if a[2] == b[2]:
        cost += 2 * power * air
    return cost + sum(rule(a, b, p, n) for rule in rules)


def phrases_of(notes):
    """Split at rests, long notes, double/repeat bars, or every two bars."""
    groups = [[0]]
    for i in range(1, len(notes)):
        p, n = notes[i - 1], notes[i]
        if (n['on'] - p['on'] - p['dur'] >= 1 - 1e-9 or p['brk'] or p['dur'] >= 2 - 1e-9
                or n['bar'] - notes[groups[-1][0]]['bar'] >= 2):
            groups.append([])
        groups[-1].append(i)
    return groups


def repeats_of(notes, phrases, options):
    """Phrases and bars that recur with identical pitch and rhythm."""
    def matches(units, origin):
        seen = defaultdict(list)
        for u in units:
            if len(u) >= 3:
                t0 = notes[u[0]][origin]
                seen[tuple((notes[i]['ps'], round(notes[i]['on'] - t0, 3),
                            round(notes[i]['dur'], 3)) for i in u)].append(u)
        return [g for g in seen.values()
                if len(g) > 1 and any(len(options[i]) > 1 for i in g[0])]

    found = matches(phrases, 'on')
    home = {i: (f, k) for f, g in enumerate(found) for k, u in enumerate(g) for i in u}
    bars = defaultdict(list)
    for i, n in enumerate(notes):
        bars[n['bar']].append(i)
    for group in matches(bars.values(), 'bar_on'):
        spots = [{home.get(i) for i in u} for u in group]
        if all(len(s) == 1 and None not in s for s in spots):
            flat = [s.pop() for s in spots]
            if len({f for f, _ in flat}) == 1 and len({k for _, k in flat}) == len(flat):
                continue
        found.append(group)
    return found


def extra(tabs):
    """How many entries differ from the most common one."""
    return len(tabs) - max(map(tabs.count, tabs))


def solve(notes, options, weights, rules=()):
    """Easiest option index per note: dynamic programming, then consistency passes."""
    if not notes:
        return []
    phrases = phrases_of(notes)
    repeats = repeats_of(notes, phrases, options)
    size = len(notes)
    local = [None] * size
    same = []
    for phrase in phrases:
        used = {options[i][0][1] for i in phrase if len({o[1] for o in options[i]}) == 1}
        pitches = defaultdict(list)
        for i in phrase:
            local[i] = [round((1 if o[1] is not None and o[1] not in used else 0)
                              + (.01 if j else 0), 9) for j, o in enumerate(options[i])]
            if len(options[i]) > 1:
                pitches[notes[i]['ps']].append(i)
        same += [g for g in pitches.values() if len(g) > 1]
    step = [None] + [[[round(move_cost(a, b, notes[i - 1], notes[i], weights, rules), 9) for b in options[i]]
                      for a in options[i - 1]] for i in range(1, size)]

    def path(pins):
        def allowed(i):
            every = range(len(options[i]))
            return [j for j in every if options[i][j][0] == pins.get(i)] or every
        best, back = {j: local[0][j] for j in allowed(0)}, []
        for i in range(1, size):
            new, link = {}, {}
            for j in allowed(i):
                low = float('inf')
                for k, cost in best.items():
                    if cost + step[i][k][j] < low - 1e-9:
                        low, link[j] = cost + step[i][k][j], k
                new[j] = low + local[i][j]
            best = new
            back.append(link)
        picks = [min(best, key=lambda j: (best[j], j))]
        for link in reversed(back):
            picks.append(link[picks[-1]])
        return picks[::-1]

    def tab(i, picks):
        return options[i][picks[i]][0]

    def total(picks):
        cost = sum(local[i][picks[i]] for i in range(size))
        cost += sum(step[i][picks[i - 1]][picks[i]] for i in range(1, size))
        cost += 1.5 * sum(extra([tab(i, picks) for i in g]) for g in same)
        for group in repeats:
            for pos in range(len(group[0])):
                edge = pos in (0, len(group[0]) - 1)
                cost += 2 * (.4 if edge else 1) * extra([tab(u[pos], picks) for u in group])
        return cost

    picks, pins = path({}), {}
    best = total(picks)
    for _ in range(3):
        moves, improved = [], False
        for group in repeats:
            n = len(group[0])
            for tabs in dict.fromkeys(tuple(tab(i, picks) for i in u) for u in group):
                moves += [{u[p]: tabs[p] for u in group for p in range(lo, hi)}
                          for lo, hi in ((0, n), (1, n - 1))]
        for g in same:
            if extra([tab(i, picks) for i in g]):
                moves += [{i: o[0] for i in g} for o in options[g[0]]]
        for move in moves:
            trial = path({**pins, **move})
            cost = total(trial)
            if cost < best - 1e-7:
                picks, best, improved = trial, cost, True
                pins.update(move)
        if not improved:
            break
    return picks


def suggest(pitches, table, current):
    """Transpositions leaving the fewest notes unplayable, smallest change first."""
    misses = {t: sum(p + t not in table for p in pitches) for t in range(-60, 61)}
    fewest = min(misses.values())
    mid = (min(pitches) + max(pitches) - min(table) - max(table)) / 2
    ranked = sorted((t for t in misses if misses[t] == fewest and t != current),
                    key=lambda t: (abs(t), abs(mid + t), t))
    top = ranked[:5]
    octave = next((t for t in ranked if t % 12 == 0), None)
    if octave is not None and not any(t % 12 == 0 for t in top):
        top = top[:4] + [octave]
    return fewest, top


def shift_name(t):
    if not t:
        return 'no transposition (original key)'
    size, way = abs(t), 'up' if t > 0 else 'down'
    if size % 12 == 0:
        return f'{way} {size // 12} octave{"s" * (size > 12)} (same key)'
    return f'{way} {size} semitone{"s" * (size > 1)} (key changes)'


def difficulty(table, pitches, t):
    """(unplayable, overblows/overdraws, bends) on a diatonic, transposed by t."""
    tabs = [table[p + t][0][0] for p in pitches if p + t in table]
    return len(pitches) - len(tabs), sum('o' in x for x in tabs), sum("'" in x for x in tabs)


def diatonic_report(table, pitches, current, span):
    """Easiest transpositions: fewest ??, then overblows, then bends, then smallest change."""
    def describe(t):
        missing, over, bends = difficulty(table, pitches, t)
        return (f'overblows: {over}, bends: {bends}'
                + (f', ??: {missing}' if missing else ''))

    now = difficulty(table, pitches, current)
    text = f'At {current:+d} ({span(current)}): {describe(current)}.'
    ranked = sorted((t for t in range(-60, 61) if difficulty(table, pitches, t) < now),
                    key=lambda t: (difficulty(table, pitches, t), abs(t)))
    if not ranked:
        return text + '\nNo transposition is easier than this one.'
    best = difficulty(table, pitches, ranked[0])[:2]
    shifts = [t for t in ranked if difficulty(table, pitches, t)[:2] == best][:5]
    return (text + '\nEasier transpositions (click one to use it):'
            + ''.join(f'\n  {t:+d}  {shift_name(t)}   {describe(t)}' for t in shifts))


def report(table, pitches, current):
    """Playability of the current transposition, with alternatives if needed."""
    if not pitches:
        return 'No notes found.'

    def span(t):
        low, high = (m21.pitch.Pitch(midi=int(p + t)).nameWithOctave.replace('-', 'b')
                     for p in (min(pitches), max(pitches)))
        return f'range {low}-{high}'

    if next(iter(table.values()))[0][1] is None:  # diatonic: no hole numbers in its table
        return diatonic_report(table, pitches, current, span)
    missing = sum(p + current not in table for p in pitches)
    if not missing:
        return f'All {len(pitches)} notes playable at {current:+d} ({span(current)}).'
    text = f'{missing} of {len(pitches)} notes are ?? ({span(current)}).'
    fewest, shifts = suggest(pitches, table, current)
    if fewest >= missing:
        return text + ('\nNo transposition plays more notes than the current setting. '
                       'Try a different harmonica key or octave.')
    text += ('\nTranspositions that make every note playable (click one to use it):' if not fewest
             else f'\nNo transposition plays every note. The best leave {fewest} as ?? (click one to use it):')
    return text + ''.join(f'\n  {t:+d}  {shift_name(t)}   {span(t)}' for t in shifts)


def check(source, kind='Chromatic', key='C', octave=None, transpose=0):
    """Report playability without writing a file."""
    pitches = [n['ps'] for n in read(source, False)[1]]
    return f'{Path(source).name}: ' + report(harmonica(kind, key, octave), pitches, transpose)


SAVE_AS = ['PDF', 'PDF + MXL', 'MXL']
def to_pdf(mxl, pdf):
    """Engrave a converted .mxl as a Letter-size PDF using only Python packages."""
    import verovio
    from reportlab.graphics import renderPDF
    from reportlab.pdfgen import canvas
    from svglib.svglib import svg2rlg
    with zipfile.ZipFile(mxl) as z:
        xml = z.read(next(n for n in z.namelist() if not n.startswith('META'))).decode()
    # The title and tempo are written by hand: the SVG converter garbles them
    speed = re.search(r'<per-minute>([^<]+)<', xml)
    xml = re.sub(r'<direction\b(?:(?!</direction>).)*?<metronome.*?</direction>', '', xml, flags=re.S)
    # Verovio forgets where its fonts are on new threads (the web app uses them), so say each time
    engraver = verovio.toolkit(False)
    engraver.setResourcePath(str(Path(verovio.__file__).parent / 'data'))
    engraver.setOptions({'pageWidth': 2159, 'pageHeight': 2794, 'scale': 100, 'pageMarginTop': 220,
                         'header': 'none', 'footer': 'none', 'lyricTopMinMargin': 3.0, 'spacingSystem': 8})
    if not engraver.loadData(xml):
        raise RuntimeError('Could not draw the PDF. Try saving as MXL.')
    page = canvas.Canvas(str(pdf), pagesize=(612, 792))
    for number in range(1, engraver.getPageCount() + 1):
        # nudge every tab down a little, clear of triplet brackets
        svg = engraver.renderToSVG(number).replace('class="verse"', 'class="verse" transform="translate(0,90)"')
        drawing = svg2rlg(io.BytesIO(svg.encode()))
        page.saveState()
        page.scale(612 / drawing.width, 792 / drawing.height)
        renderPDF.draw(drawing, page, 0, 0)
        page.restoreState()
        if number == 1:
            title = Path(mxl).stem.replace('_', ' ')
            width = page.stringWidth(title, 'Times-Roman', 20)
            page.setFont('Times-Roman', min(20, 20 * 540 / width))  # long titles shrink to fit
            page.drawCentredString(306, 752, title)
            if speed:
                page.setFont('Times-Roman', 11)
                page.drawString(40, 734, f'Tempo: {speed[1]} BPM')
        page.showPage()
    page.save()


def export(mxl, save_as):
    """Return the saved files for one converted song, making a PDF if asked."""
    if save_as == 'MXL':
        return [mxl]
    pdf = mxl.with_suffix('.pdf')
    to_pdf(mxl, pdf)
    if save_as == 'PDF':
        mxl.unlink()
        return [pdf]
    return [pdf, mxl]


def convert(source, target, kind='Chromatic', key='C', octave=None, transpose=0, style=STYLES[0],
            weights=STYLE_PRESETS['Fewest slide changes'], rules=()):
    """Write a tabbed .mxl and return a status message."""
    table = harmonica(kind, key, octave)
    score, targets = read(source, style == STYLES[1])
    playable = []
    for n in targets:
        n['el'].lyric = '??'
        pitch = n['ps'] + transpose
        if pitch in table:
            playable.append({**n, 'ps': pitch})
        elif playable and n['brk']:
            playable[-1]['brk'] = True
    options = [table[n['ps']] for n in playable]
    for n, opts, j in zip(playable, options, solve(playable, options, weights, rules)):
        n['el'].lyric = opts[j][0]
    score.write('mxl', fp=str(target))

    return (f'{Path(source).name}: saved as {Path(target).name}\n'
            + report(table, [n['ps'] for n in targets], transpose))


def free_name(folder, source, used, label=''):
    stem = f'{Path(source).stem} tab' + (f' - {label}' if label else '')
    name, n = f'{stem}.mxl', 2
    while name.lower() in used:
        name, n = f'{stem} ({n}).mxl', n + 1
    used.add(name.lower())
    return Path(folder) / name


def desktop():
    if sys.platform == 'win32':   # handles a Desktop redirected to OneDrive
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 16, None, 0, buf) == 0:
            return Path(buf.value)
    return Path.home() / 'Desktop'


def main():
    import json, os, subprocess
    import tkinter as tk
    from tkinter import filedialog, ttk

    memory = Path.home() / '.sheet2tab.json'
    try:
        saved = json.loads(memory.read_text())
    except (OSError, ValueError):
        saved = {}

    root = tk.Tk()
    root.title('Sheet2Tab - Harmonica Tab Converter')
    root.minsize(720, 700)
    ttk.Style().configure('Hint.TLabel', foreground='gray40')
    flat = {}
    body = ttk.Frame(root, padding=10)
    body.pack(fill='both', expand=True)

    def section(title, grow=False):
        box = ttk.LabelFrame(body, text=title, padding=8)
        box.pack(fill='both' if grow else 'x', expand=grow, pady=(0, 10))
        return box

    def row(parent, **pad):
        frame = ttk.Frame(parent)
        frame.pack(fill='x', **pad)
        return frame

    def label(parent, text, **options):
        ttk.Label(parent, text=text, **options).pack(side='left', padx=(0, 6))

    def button(parent, text, command, side='left', **options):
        widget = ttk.Button(parent, text=text, command=command, **options)
        widget.pack(side=side, padx=(0, 6))
        return widget

    def dropdown(parent, values, name, width):
        box = ttk.Combobox(parent, values=values, width=width, state='readonly')
        box.set(saved[name] if saved.get(name) in values else values[0])
        box.pack(side='left', padx=(0, 20))
        return box

    harp = section('Harmonica')
    music = section('Sheet music files', grow=True)
    output = section('Output folder')

    line = row(harp)
    label(line, 'Type:')
    kind = tk.StringVar(value=saved.get('type', 'Chromatic'))
    for name in ('Chromatic', 'Diatonic'):
        ttk.Radiobutton(line, text=name, value=name, variable=kind).pack(side='left', padx=(0, 8))
    label(line, '    Key:')
    key = dropdown(line, KEYS, 'key', 4)
    label(line, 'Hole-1 octave:')
    octave = dropdown(line, ['Auto', '2', '3', '4', '5'], 'octave', 5)

    line = row(harp, pady=(8, 0))
    label(line, 'Transpose (semitones):')
    shift = ttk.Spinbox(line, from_=-36, to=36, width=5)
    shift.set(0)
    shift.pack(side='left', padx=(0, 8))
    button(line, 'Reset', lambda: shift.set(0))
    label(line, '+ = higher, - = lower', style='Hint.TLabel')
    label(row(harp, pady=(4, 0)), 'Auto octave: keys C to F# start in octave 4, G to B in octave 3. '
          'Choose 3 with key F for a Low F.', style='Hint.TLabel')

    line = row(harp, pady=(8, 0))
    label(line, 'Play style:')
    play = dropdown(line, list(STYLE_PRESETS) + ['Custom'], 'play', 22)
    label(line, 'Output shows:')
    view = dropdown(line, STYLES, 'style', 14)

    line = row(harp, pady=(8, 0))
    label(line, 'Effort of:')
    start = saved.get('weights') or STYLE_PRESETS.get(play.get(), (2, 7, 1))
    weights = [tk.StringVar(value=str(w)) for w in start]
    for text, var in zip(('breath change', 'slide change', 'each hole moved'), weights):
        label(line, text)
        box = ttk.Spinbox(line, from_=0, to=20, increment=.5, width=4, textvariable=var,
                          command=lambda: play.set('Custom'))
        box.pack(side='left', padx=(0, 14))
        box.bind('<KeyRelease>', lambda _: play.set('Custom'))

    def preset(_):
        for var, w in zip(weights, STYLE_PRESETS.get(play.get(), ())):
            var.set(str(w))

    play.bind('<<ComboboxSelected>>', preset)

    line = row(harp, pady=(8, 0))
    own = tk.BooleanVar(value=saved.get('own', False))
    ttk.Checkbutton(line, text='Use my own rules (sheet2tab_rules.py)', variable=own).pack(side='left', padx=(0, 10))

    def show_rules():
        try:
            if not RULES_FILE.exists():
                RULES_FILE.write_text(STARTER_RULES)
            reveal(RULES_FILE.parent)
        except OSError as e:
            say(f'Could not create the rules file: {e}')

    button(line, 'Show rules file', show_rules)

    line = row(output)
    folder = tk.StringVar(value=saved.get('folder') or str(desktop() / 'HarmonicaTabs'))
    auto = tk.BooleanVar(value=saved.get('open', False))

    def reveal(path):
        try:
            if sys.platform == 'win32':
                os.startfile(path)
            else:
                subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', str(path)])
        except OSError as e:
            say(f'Could not open {path}: {e}')

    def open_folder():
        try:
            Path(folder.get()).mkdir(parents=True, exist_ok=True)
            reveal(folder.get())
        except OSError as e:
            say(f'Could not open the folder: {e}')

    def choose_folder():
        folder.set(filedialog.askdirectory(initialdir=folder.get()) or folder.get())

    button(line, 'Open Folder', open_folder, 'right')
    button(line, 'Change\u2026', choose_folder, 'right')
    ttk.Label(line, textvariable=folder).pack(side='left')
    line = row(output, pady=(6, 0))
    label(line, 'Save as:')
    save_as = dropdown(line, SAVE_AS, 'save_as', 12)
    ttk.Checkbutton(line, text='Open folder when done', variable=auto).pack(side='left')

    line = ttk.Frame(music)
    line.pack(side='bottom', fill='x', pady=(8, 0))
    files, made, busy = [], {}, dict(on=False, stop=False, quit=False)

    def refresh():
        listbox.delete(0, 'end')
        for f in files:
            listbox.insert('end', f'{Path(f).name}    ({Path(f).parent})')
        count.config(text=f'{len(files)} file' + 's' * (len(files) != 1))

    def add(paths):
        paths = [str(p) for p in paths]
        if paths:
            saved['last'] = str(Path(paths[0]).parent)
            files.extend(p for p in dict.fromkeys(paths) if p not in files)
            refresh()

    def start_dir():
        return saved.get('last', str(Path.home()))

    def add_files(*_):
        add(filedialog.askopenfilenames(initialdir=start_dir(), filetypes=[('Music files', EXTS)]))

    def add_folder():
        chosen = filedialog.askdirectory(initialdir=start_dir())
        if chosen:
            found = sorted(p for p in Path(chosen).iterdir() if p.suffix.lower() in EXTS[:2] + EXTS[3:])
            add(found)
            if not found:
                say('No sheet music or MIDI files in that folder.')

    def remove(*_):
        for i in reversed(listbox.curselection()):
            del files[i]
        refresh()

    def clear():
        files.clear()
        refresh()

    for text, command in (('Add files\u2026', add_files), ('Add folder\u2026', add_folder),
                          ('Remove selected', remove), ('Clear all', clear)):
        button(line, text, command)
    count = ttk.Label(line, text='0 files', style='Hint.TLabel')
    count.pack(side='right')
    ttk.Label(music, text='Double-click a converted song to open its tab.  Delete removes selected songs.',
              style='Hint.TLabel').pack(side='bottom', anchor='w', pady=(4, 0))
    listbox = tk.Listbox(music, height=4, selectmode='extended', activestyle='none', **flat)
    scroll = ttk.Scrollbar(music, command=listbox.yview)
    scroll.pack(side='right', fill='y')
    listbox.pack(fill='both', expand=True)
    listbox.config(yscrollcommand=scroll.set)

    line = row(body, pady=(0, 10))
    convert_button = button(line, 'Convert', lambda: batch(True))
    suggest_button = button(line, 'Suggest Transpositions', lambda: batch(False))
    stop_button = button(line, 'Cancel', lambda: busy.update(stop=True), state='disabled')
    status = ttk.Label(line, text='Ready.', width=24, anchor='e')
    status.pack(side='right')
    progress = ttk.Progressbar(line)
    progress.pack(side='left', fill='x', expand=True, padx=(6, 6))

    log = tk.Text(section('Log', grow=True), height=6, wrap='word', state='disabled', **flat)
    log.pack(fill='both', expand=True)
    log.tag_config('link', foreground='blue', underline=True)

    def use_suggestion(_):
        shift.set(int(log.get('current linestart', 'current lineend').split()[0]))
        status.config(text=f'Transpose set to {int(shift.get()):+d}')

    log.tag_bind('link', '<Button-1>', use_suggestion)
    log.tag_bind('link', '<Enter>', lambda _: log.config(cursor='hand2'))
    log.tag_bind('link', '<Leave>', lambda _: log.config(cursor=''))

    def say(text):
        log.config(state='normal')
        for part in text.split('\n'):
            log.insert('end', part + '\n', 'link' if part.startswith(('  +', '  -')) else '')
        log.config(state='disabled')
        log.see('end')

    def save():
        saved.update(type=kind.get(), key=key.get(), octave=octave.get(), style=view.get(),
                     open=auto.get(), folder=folder.get(),
                     play=play.get(), save_as=save_as.get(), own=own.get(), weights=[v.get() for v in weights])
        try:
            memory.write_text(json.dumps(saved))
        except OSError:
            pass

    def batch(write):
        if busy['on']:
            return
        if not files:
            return say('Add some sheet music first.')
        try:
            semitones = int(shift.get())
        except ValueError:
            return say('Transpose must be a whole number.')
        try:
            costs = tuple(float(v.get()) for v in weights)
            rules = load_rules() if write and own.get() else ()
        except Exception as e:
            return say(f'Check your effort numbers or rules file: {e}')
        save()
        label_name = '' if play.get() == 'Fewest slide changes' else play.get()
        if rules:
            label_name = (label_name + ' my rules').strip()
        settings = (kind.get(), key.get(), None if octave.get() == 'Auto' else int(octave.get()), semitones)
        todo, out, look, fmt = list(files), Path(folder.get()), view.get(), save_as.get()
        used, done, failed = set(), 0, 0
        busy.update(on=True, stop=False)
        convert_button.config(state='disabled')
        suggest_button.config(state='disabled')
        stop_button.config(state='normal')
        progress.config(maximum=len(todo), value=0)
        say('\u2500' * 40)
        for i, f in enumerate(todo):
            status.config(text=f'{"Converting" if write else "Checking"} {i + 1} of {len(todo)}\u2026')
            root.update()
            if busy['stop']:
                break
            try:
                if write:
                    out.mkdir(parents=True, exist_ok=True)
                    target = free_name(out, f, used, label_name)
                    say(convert(f, target, *settings, look, costs, rules))
                    made[f] = target
                    root.update()
                    saved_files = export(target, fmt)
                    made[f] = saved_files[0]
                    say('Files: ' + ', '.join(p.name for p in saved_files))
                else:
                    say(check(f, *settings))
                done += 1
            except Exception as e:
                failed += 1
                say(f'{Path(f).name}: FAILED ({e})')
            progress.config(value=i + 1)
        busy['on'] = False
        if busy['quit']:
            return root.destroy()
        convert_button.config(state='normal')
        suggest_button.config(state='normal')
        stop_button.config(state='disabled')
        status.config(text=('Cancelled: ' if busy['stop'] else '') + f'{done} done, {failed} failed')
        if write and done and auto.get():
            reveal(out)

    def open_tab(_):
        picked = listbox.curselection()
        if picked:
            target = made.get(files[picked[0]])
            if target and target.exists():
                reveal(target)
            else:
                say('Convert that song first, then double-click to open its tab.')

    def close():
        if busy['on']:
            busy.update(stop=True, quit=True)
        else:
            save()
            root.destroy()

    listbox.bind('<Double-Button-1>', open_tab)
    listbox.bind('<Delete>', remove)
    listbox.bind('<BackSpace>', remove)
    root.bind('<Return>', lambda _: batch(True))
    root.bind('<Control-o>', add_files)
    root.protocol('WM_DELETE_WINDOW', close)
    root.mainloop()


if __name__ == '__main__':
    main()
