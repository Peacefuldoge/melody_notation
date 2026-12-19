"""Pure score mutations shared by GUI, Codex and DeepSeek Harness MCP tools."""
from __future__ import annotations
from copy import deepcopy
from dataclasses import replace
from .core import KEYS, Note, Score, ORNAMENTS, parse_text, text_from_score

DURATIONS = (0.125, 0.25, 0.375, 0.5, 0.75, 0.875, 1, 1.5, 1.75, 2, 3, 4)
CANONICAL_LENGTHS = (4.0, 3.0, 2.0, 1.75, 1.5, 1.0, 0.875, 0.75, 0.5, 0.375, 0.25, 0.125)


def get_note(score: Score, bar: int, index: int):
    """Return a note at a **one-indexed** measure/note position."""
    if not 1 <= bar <= len(score.measures):
        raise IndexError(f'Measure {bar} out of range (1..{len(score.measures)})')
    notes = score.measures[bar - 1]
    if not 1 <= index <= len(notes):
        raise IndexError(f'Note {index} out of range in measure {bar}')
    return notes[index - 1]


def update_note(score: Score, bar: int, index: int, *, degree: int | None = None,
                octave: int | None = None, beats: float | None = None,
                accidental: int | None = None, ornament: str | None = None) -> Score:
    """Return new score with a changed note; temporarily incomplete bars are allowed."""
    s = deepcopy(score)
    n = get_note(s, bar, index)
    values = dict(degree=n.degree if degree is None else int(degree),
                  octave=n.octave if octave is None else int(octave),
                  beats=n.beats if beats is None else float(beats),
                  accidental=n.accidental if accidental is None else int(accidental),
                  ornament=n.ornament if ornament is None else str(ornament))
    if values['degree'] not in range(8): raise ValueError('Degree must be 0..7')
    if not -3 <= values['octave'] <= 3: raise ValueError('Octave must be between -3 and +3')
    if values['beats'] not in DURATIONS: raise ValueError(f'Beats must be one of {DURATIONS}')
    if values['accidental'] not in (-1,0,1): raise ValueError('Accidental must be -1, 0 or 1')
    if values['ornament'] not in ORNAMENTS: raise ValueError(f'Unsupported ornament {values["ornament"]}')
    if values['degree'] == 0:
        if ornament is None: values['ornament'] = ''
        if values['ornament']: raise ValueError('Rest cannot carry an ornament')
        if octave is None: values['octave'] = 0
        if accidental is None: values['accidental'] = 0
        if values['accidental'] != 0 or values['octave'] != 0:
            raise ValueError('Rest must be in base octave with no accidental')
        if n.slur_start or n.slur_end:
            raise ValueError('Remove the slur before changing its endpoint to a rest')
    s.measures[bar-1][index-1] = replace(n, **values, token='', dotted=0)
    return parse_text(text_from_score(s), strict=False)


def _positions(score: Score):
    return [(bi,ni) for bi,notes in enumerate(score.measures,1)
            for ni,_ in enumerate(notes,1)]


def existing_slurs(score: Score):
    start = None
    spans = []
    for pos in _positions(score):
        n = get_note(score,*pos)
        if n.slur_start:
            if start is not None: raise ValueError('Nested slurs are unsupported')
            start = pos
        if n.slur_end:
            if start is None: raise ValueError('Slur end without start')
            spans.append((start,pos))
            start = None
    if start is not None: raise ValueError('Unclosed slur')
    return spans


def add_slur(score: Score, start_bar: int, start_note: int, end_bar: int, end_note: int) -> Score:
    """Add a notation slur, allowing it to extend across bars and score rows."""
    start, end = (start_bar,start_note),(end_bar,end_note)
    allpos = _positions(score)
    if start not in allpos or end not in allpos: raise IndexError('Slur endpoint out of range')
    a,b = allpos.index(start),allpos.index(end)
    if b <= a: raise ValueError('Slur end must be later than its start')
    for pos in allpos[a:b+1]:
        if get_note(score,*pos).degree == 0: raise ValueError('Slur cannot include rests')
    for old_start,old_end in existing_slurs(score):
        oa,ob = allpos.index(old_start),allpos.index(old_end)
        if not (b < oa or a > ob): raise ValueError('Slur overlaps an existing slur')
    s=deepcopy(score)
    get_note(s,*start).slur_start=True
    get_note(s,*end).slur_end=True
    return s


def clear_slur(score: Score, bar: int, index: int) -> Score:
    """Remove the slur containing a note. Unrelated slurs stay untouched."""
    pos=(bar,index)
    allpos=_positions(score)
    if pos not in allpos: raise IndexError('Note out of range')
    at=allpos.index(pos)
    for start,end in existing_slurs(score):
        if allpos.index(start)<=at<=allpos.index(end):
            s=deepcopy(score)
            get_note(s,*start).slur_start=False
            get_note(s,*end).slur_end=False
            return s
    raise ValueError('Selected note is not part of a slur')


def insert_note(score:Score, bar:int, index:int, degree:int=1, beats:float=1) -> Score:
    """Insert before one-indexed position; bar may be overfull until user fixes timing."""
    s=deepcopy(score)
    if not 1<=bar<=len(s.measures): raise IndexError('Measure out of range')
    if not 1<=index<=len(s.measures[bar-1])+1: raise IndexError('Insert position out of range')
    from .core import Note
    if degree not in range(8) or beats not in DURATIONS: raise ValueError('Invalid note')
    s.measures[bar-1].insert(index-1,Note(degree=degree,beats=beats))
    return parse_text(text_from_score(s), strict=False)


def delete_note(score:Score, bar:int, index:int) -> Score:
    s=deepcopy(score)
    n=get_note(s,bar,index)
    if n.slur_start or n.slur_end: raise ValueError('Remove slur before deleting endpoint')
    # Empty measures are valid editing canvases in v0.4.7; removing the
    # final note returns to the blank state rather than blocking deletion.
    del s.measures[bar-1][index-1]
    return s


def _split_canonical_beats(total: float, max_chunk: float | None = None) -> list[float]:
    """Decompose a positive beat duration into canonical jianpu note lengths."""
    rem = round(float(total), 6)
    limit = float(max_chunk) if max_chunk is not None else float('inf')
    parts: list[float] = []
    while rem > 1e-5:
        chosen = next(
            (length for length in CANONICAL_LENGTHS
             if length <= rem + 1e-6 and length <= limit + 1e-6),
            None,
        )
        if chosen is None:
            # Tiny floating remainder smaller than 1/8 beat: stop cleanly.
            if rem < 0.0625:
                break
            chosen = 0.125
        parts.append(chosen)
        rem = round(rem - chosen, 6)
    return parts


def merge_bar_rests(notes: list[Note], beats_per_bar: float) -> list[Note]:
    """Merge consecutive rests inside a measure into canonical durations.

    A measure consisting solely of rests matching ``beats_per_bar`` collapses
    into a single full-measure rest ``Note(0, beats=beats_per_bar, token='R')``.
    Empty measures are preserved as ``[]``.
    """
    if not notes:
        return []
    merged: list[Note] = []
    rest_acc = 0.0

    def flush_rests():
        nonlocal rest_acc
        if rest_acc > 1e-5:
            for chunk in _split_canonical_beats(rest_acc):
                merged.append(Note(0, beats=chunk))
            rest_acc = 0.0

    for n in notes:
        if n.degree == 0:
            rest_acc = round(rest_acc + n.beats, 6)
        else:
            flush_rests()
            merged.append(deepcopy(n))
    flush_rests()

    if merged and all(n.degree == 0 for n in merged):
        total = sum(n.beats for n in merged)
        if abs(total - beats_per_bar) <= 1e-5:
            return [Note(0, beats=float(beats_per_bar), token='R')]
    return merged


def bar_beat_status(score: Score, bar: int) -> tuple[float, float, float]:
    """Return ``(used, capacity, remaining)`` beats for 1-indexed ``bar``."""
    if not 1 <= bar <= len(score.measures):
        raise IndexError(f'Measure {bar} out of range (1..{len(score.measures)})')
    used = round(sum(n.beats for n in score.measures[bar - 1]), 6)
    capacity = round(float(score.beats_per_bar), 6)
    remaining = round(capacity - used, 6)
    return used, capacity, remaining


def reflow_measures(score: Score) -> Score:
    """Re-pack all notes cleanly into ``beats_per_bar`` measures.

    Flattens notes in order, merges adjacent rests, splits notes that cross
    measure boundaries into valid ``DURATIONS``, pads an incomplete final bar
    with clean rests, prunes out-of-range ``key_changes``, and returns a
    strictly valid ``Score``.
    """
    bar_cap = float(score.beats_per_bar)
    flat: list[Note] = [deepcopy(n) for bar in score.measures for n in bar]
    if not flat:
        empty = Score(
            title=score.title,
            key=score.key,
            bpm=score.bpm,
            numerator=score.numerator,
            denominator=score.denominator,
            measures=[[]],
            key_changes={},
        )
        empty.validate(strict=True)
        return empty

    # Pre-merge adjacent rests in the flat stream before packing.
    stream: list[Note] = []
    rest_buf = 0.0
    for n in flat:
        if n.degree == 0:
            rest_buf = round(rest_buf + n.beats, 6)
        else:
            if rest_buf > 1e-5:
                stream.append(Note(0, beats=rest_buf))
                rest_buf = 0.0
            stream.append(n)
    if rest_buf > 1e-5:
        stream.append(Note(0, beats=rest_buf))

    measures: list[list[Note]] = [[]]
    used = 0.0

    for item in stream:
        rem = round(float(item.beats), 6)
        chunks_to_place: list[tuple[int, float]] = []
        # Compute bar-aware chunks before emitting so slur_start / slur_end stay accurate.
        temp_bar = len(measures) - 1
        temp_used = used
        while rem > 1e-5:
            room = round(bar_cap - temp_used, 6)
            if room <= 1e-5:
                temp_bar += 1
                temp_used = 0.0
                room = bar_cap
            take = min(rem, room)
            pieces = _split_canonical_beats(take, max_chunk=room)
            if not pieces:
                break
            for piece in pieces:
                chunks_to_place.append((temp_bar, piece))
                temp_used = round(temp_used + piece, 6)
                rem = round(rem - piece, 6)
                if bar_cap - temp_used <= 1e-5:
                    temp_bar += 1
                    temp_used = 0.0

        for idx, (bar_idx, piece) in enumerate(chunks_to_place):
            while len(measures) <= bar_idx:
                measures.append([])
            is_first = (idx == 0)
            is_last = (idx == len(chunks_to_place) - 1)
            if item.degree == 0:
                measures[bar_idx].append(Note(0, beats=piece))
            else:
                measures[bar_idx].append(Note(
                    degree=item.degree,
                    octave=item.octave,
                    beats=piece,
                    accidental=item.accidental,
                    slur_start=item.slur_start if is_first else False,
                    slur_end=item.slur_end if is_last else False,
                    ornament=item.ornament if is_first else '',
                ))
        if chunks_to_place:
            used = round(sum(n.beats for n in measures[-1]), 6)

    # Pad final incomplete bar with canonical rests.
    if measures and measures[-1]:
        final_rem = round(bar_cap - sum(n.beats for n in measures[-1]), 6)
        if final_rem > 1e-5:
            for chunk in _split_canonical_beats(final_rem):
                measures[-1].append(Note(0, beats=chunk))

    cleaned = [merge_bar_rests(bar, bar_cap) for bar in measures if bar]
    if not cleaned:
        cleaned = [[]]

    pruned_changes = {
        int(b): k for b, k in score.key_changes.items()
        if 2 <= int(b) <= len(cleaned) and str(k).upper() in KEYS
    }
    result = Score(
        title=score.title,
        key=score.key,
        bpm=score.bpm,
        numerator=score.numerator,
        denominator=score.denominator,
        measures=cleaned,
        key_changes=pruned_changes,
    )
    result.validate(strict=True)
    return parse_text(text_from_score(result), strict=True)


def smart_insert_note(
    score: Score,
    degree: int = 1,
    beats: float = 1.0,
    octave: int = 0,
    accidental: int = 0,
) -> tuple[Score, int, int]:
    """Append a note to the last bar if it fits; otherwise start a new bar.

    Never creates an overfull red measure when appending notes.
    Returns ``(new_score, bar_number_1based, note_index_1based)``.
    """
    degree = int(degree)
    octave = int(octave)
    beats = float(beats)
    accidental = int(accidental)
    if degree not in range(8):
        raise ValueError('Degree must be 0..7')
    if not -3 <= octave <= 3:
        raise ValueError('Octave must be between -3 and +3')
    if beats not in DURATIONS:
        raise ValueError(f'Beats must be one of {DURATIONS}')
    if accidental not in (-1, 0, 1):
        raise ValueError('Accidental must be -1, 0 or 1')
    if degree == 0 and (octave != 0 or accidental != 0):
        raise ValueError('Rest must be in base octave with no accidental')

    s = deepcopy(score)
    if not s.measures:
        s.measures = [[]]
    bpb = float(s.beats_per_bar)
    new_note = Note(degree=degree, octave=octave, beats=beats, accidental=accidental)
    last_bar = s.measures[-1]
    if not last_bar:
        last_bar.append(new_note)
    elif (
        len(last_bar) == 1
        and last_bar[0].degree == 0
        and abs(last_bar[0].beats - bpb) <= 1e-5
        and beats <= bpb + 1e-5
    ):
        # Replace a placeholder full-bar rest ('R') in place.
        last_bar[0] = new_note
    else:
        used, _, remaining = bar_beat_status(s, len(s.measures))
        if remaining >= beats - 1e-5:
            last_bar.append(new_note)
        else:
            # Pad unfinished space in the previous bar so it stays rhythm-valid.
            if used < bpb - 1e-5:
                for chunk in _split_canonical_beats(round(bpb - used, 6)):
                    last_bar.append(Note(degree=0, beats=chunk))
                s.measures[-1] = merge_bar_rests(last_bar, bpb)
            s.measures.append([new_note])
    target_bar = len(s.measures)
    target_index = len(s.measures[-1])
    return parse_text(text_from_score(s), strict=False), target_bar, target_index
