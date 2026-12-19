"""Tests for Suggestions 1 + 2 + 3: Quantization Grids, Beat-Group Engraving, and Measure Reflow."""
from __future__ import annotations

import math
import os
from pathlib import Path
import wave
import numpy as np
import pytest

from melody_notation.core import Note, Score, blank_score_text, parse_text, text_from_score
from melody_notation.editing import (
    bar_beat_status,
    merge_bar_rests,
    reflow_measures,
    smart_insert_note,
)
from melody_notation.performance import PerformanceSession
from melody_notation.audio_to_score import transcribe_wav_to_score, transcribe_wav_to_jianpu
from melody_notation.png import render_score, score_measure_layout


def _write_wav(path: Path, pitches: list[int | None], *, note_sec: float = 0.5, sr: int = 22050) -> Path:
    chunks: list[np.ndarray] = []
    n_samples = int(round(note_sec * sr))
    fade = min(int(0.012 * sr), max(1, n_samples // 6))
    for pitch in pitches:
        if pitch is None:
            chunks.append(np.zeros(n_samples, dtype=np.float32))
            continue
        freq = 440.0 * (2.0 ** ((pitch - 69) / 12.0))
        t = np.arange(n_samples, dtype=np.float64) / sr
        sig = 0.85 * np.sin(2.0 * math.pi * freq * t) + 0.15 * np.sin(4.0 * math.pi * freq * t)
        env = np.ones(n_samples, dtype=np.float64)
        env[:fade] = np.linspace(0.0, 1.0, fade)
        env[-fade:] = np.linspace(1.0, 0.0, fade)
        chunks.append((sig * env * 0.5).astype(np.float32))
    audio = np.concatenate(chunks)
    pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype('<i2')
    with wave.open(str(path), 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return path


def test_merge_bar_rests_canonical_and_full_bar():
    assert merge_bar_rests([], 4.0) == []

    mixed = [
        Note(1, beats=1.0),
        Note(0, beats=0.25),
        Note(0, beats=0.25),
        Note(0, beats=0.5),
        Note(5, beats=1.0),
        Note(0, beats=0.5),
        Note(0, beats=0.5),
    ]
    merged = merge_bar_rests(mixed, 4.0)
    assert [(n.degree, n.beats) for n in merged] == [(1, 1.0), (0, 1.0), (5, 1.0), (0, 1.0)]

    full_rest = [Note(0, beats=1.0), Note(0, beats=1.0), Note(0, beats=2.0)]
    collapsed = merge_bar_rests(full_rest, 4.0)
    assert len(collapsed) == 1
    assert collapsed[0].degree == 0
    assert collapsed[0].beats == 4.0
    assert collapsed[0].token == 'R'


def test_bar_beat_status_used_capacity_remaining():
    s = parse_text('title: T\nkey: C\ntime: 4/4\nbpm: 120\nnotes:\n| 1 2 3 4 | 1 2 3/2 | 1 2 3 4 5 |', strict=False)
    assert bar_beat_status(s, 1) == (4.0, 4.0, 0.0)
    assert bar_beat_status(s, 2) == (2.5, 4.0, 1.5)
    assert bar_beat_status(s, 3) == (5.0, 4.0, -1.0)
    with pytest.raises(IndexError):
        bar_beat_status(s, 0)
    with pytest.raises(IndexError):
        bar_beat_status(s, 4)


def test_reflow_measures_overfull_crossbar_rest_merge_and_key_changes():
    # Overfull bar 1 (5 beats), partial bar 2 with consecutive rests and cross-bar 2-beat note
    src = (
        'title: Reflow\nkey: C\ntime: 4/4\nbpm: 120\n'
        'key_changes: 2=G, 9=Bb\n'
        'notes:\n| 1 2 3 4 5 | 0/2 0/2 6 - 7 |\n'
    )
    broken = parse_text(src, strict=False)
    assert broken.validate()  # invalid before reflow

    fixed = reflow_measures(broken)
    assert fixed.validate(strict=True) == []
    # Total duration: 5 + (0.5 + 0.5 + 2 + 1) = 9 beats -> 3 bars of 4/4 (last padded with 3-beat rest)
    assert len(fixed.measures) == 3
    assert [round(sum(n.beats for n in bar), 4) for bar in fixed.measures] == [4.0, 4.0, 4.0]
    # Key change at bar 2 preserved; out-of-range bar 9 pruned
    assert fixed.key_changes == {2: 'G'}
    # Consecutive 0/2 0/2 merged into a single 1-beat rest in bar 2
    assert fixed.measures[1][0].degree == 5
    assert fixed.measures[1][1].degree == 0 and fixed.measures[1][1].beats == 1.0
    assert fixed.measures[1][2].degree == 6 and fixed.measures[1][2].beats == 2.0

    # Cross-bar 2-beat note splitting preserves strict validity & round-trip text
    cross = parse_text('title: Cross\nkey: C\ntime: 4/4\nbpm: 120\nnotes:\n| 1 2 3 4 - |\n', strict=False)
    repacked = reflow_measures(cross)
    assert repacked.validate(strict=True) == []
    assert len(repacked.measures) == 2
    assert repacked.measures[0][-1].degree == 4 and repacked.measures[0][-1].beats == 1.0
    assert repacked.measures[1][0].degree == 4 and repacked.measures[1][0].beats == 1.0

    # Blank score stays clean blank score
    blank = parse_text(blank_score_text(), strict=False)
    assert reflow_measures(blank).measures == [[]]


def test_smart_insert_note_avoids_overfull_bars():
    score = parse_text(blank_score_text(), strict=False)
    for expected_idx in range(1, 5):
        score, bar, idx = smart_insert_note(score, degree=expected_idx, beats=1.0)
        assert (bar, idx) == (1, expected_idx)
    assert score.validate(strict=True) == []

    # 5th quarter note must roll into bar 2 instead of creating a 5-beat red bar
    score, bar, idx = smart_insert_note(score, degree=5, beats=1.0)
    assert (bar, idx) == (2, 1)
    assert len(score.measures) == 2
    assert bar_beat_status(score, 1) == (4.0, 4.0, 0.0)
    assert bar_beat_status(score, 2) == (1.0, 4.0, 3.0)

    # Adding a 4-beat note when only 3 beats remain starts bar 3
    score, bar, idx = smart_insert_note(score, degree=6, beats=4.0)
    assert (bar, idx) == (3, 1)
    assert bar_beat_status(score, 3) == (4.0, 4.0, 0.0)


def test_audio_to_score_quantum_grids_and_rest_merging(tmp_path: Path):
    wav_path = _write_wav(tmp_path / 'two_notes.wav', [60, 64], note_sec=0.5)
    # Default quantum is 0.5 (eighth-note grid)
    score_default, info_default = transcribe_wav_to_score(wav_path, key='C', bpm=120)
    assert info_default['quantum'] == 0.5
    assert score_default.validate(strict=True) == []
    assert all(n.beats >= 0.5 for bar in score_default.measures for n in bar)
    # Trailing rest should be cleanly merged (not fragmented into multiple 0/2 rests)
    rests_in_bar1 = [n for n in score_default.measures[0] if n.degree == 0]
    assert len(rests_in_bar1) <= 1

    # Explicit 0.25 and 0.125 grids work cleanly
    for q in (0.25, 0.125):
        res = transcribe_wav_to_jianpu(wav_path, key='C', bpm=120, quantum=q)
        assert res['quantum'] == q
        assert parse_text(res['source_text'], strict=True).measures

    with pytest.raises(ValueError, match='quantization'):
        transcribe_wav_to_jianpu(wav_path, quantum=0.3)


def test_performance_session_quantum_grids_and_rest_merging():
    blank = parse_text(blank_score_text(), strict=False)
    # Explicit quantum=0.5 honors 0.5 grid without auto-subdividing to 0.125 even for fast notes
    session_half = PerformanceSession(blank, quantum=0.5)
    for i, pitch in enumerate((60, 62, 64, 67)):
        t = 10.0 + i * 0.08
        session_half.note_on(pitch, now=t)
        session_half.note_off(pitch, now=t + 0.06)
    score_half = session_half.notation()
    assert score_half.validate(strict=True) == []
    assert min(n.beats for bar in score_half.measures for n in bar) >= 0.5
    # Trailing rests merged cleanly
    rests = [n for n in score_half.measures[-1] if n.degree == 0]
    assert len(rests) <= 1

    # Explicit 0.125 grid works
    session_fine = PerformanceSession(blank, quantum=0.125)
    session_fine.note_on(60, now=1.0)
    session_fine.note_off(60, now=1.05)
    score_fine = session_fine.notation()
    assert score_fine.validate(strict=True) == []

    with pytest.raises(ValueError):
        PerformanceSession(blank, quantum=1.0)


def test_png_auto_wrap_beaming_weighted_spacing_and_dashes():
    # 1. Auto-wrap (bars_per_row == 0): normal bars pack up to 4/row; dense bars wrap earlier
    normal = parse_text(
        'title: Normal\nkey: C\ntime: 4/4\nbpm: 120\nnotes:\n'
        '| 1 2 3 4 | 5 6 7 1\' | 1 2 3 4 | 5 6 7 1\' | 1 - - - |\n'
    )
    positions, rows, width = score_measure_layout(normal, 0, 1440)
    assert rows == 2
    assert [r for r, _, _ in positions] == [0, 0, 0, 0, 1]
    assert width == 1440

    dense = parse_text(blank_score_text(), strict=False)
    dense.measures = [[Note((i % 7) + 1, beats=0.25) for i in range(16)] for _ in range(4)]
    d_pos, d_rows, d_width = score_measure_layout(dense, 0, 1200)
    assert d_rows == 4  # each dense bar (~1028px) wraps onto its own clean row instead of 4000px wide
    assert d_width == 1200

    # 2. Duration-weighted spacing + non-overlapping hitboxes + traditional dashes '-'
    weighted = parse_text('title: Weighted\nkey: C\ntime: 4/4\nbpm: 120\nnotes:\n| 1/4 2/4 3/2 5 - 6 |\n')
    im_w, hits_w = render_score(weighted, bars_per_row=1, width=1000)
    bar1_hits = sorted((idx, box) for bi, idx, box in hits_w if bi == 1)
    assert len(bar1_hits) == 5
    # Strictly non-overlapping hitboxes
    assert all(a[1][2] < b[1][0] for a, b in zip(bar1_hits, bar1_hits[1:]))
    # Distance from note 4 (2 beats) to note 5 is wider than distance from note 1 (0.25) to note 2 (0.25)
    c = [(box[0] + box[2]) / 2.0 for _, box in bar1_hits]
    assert (c[4] - c[3]) > (c[1] - c[0])

    # 3. Beat-group beaming: 1/2 2/2 (beat 0) beamed, gap before 3/2 4/2 (beat 1) beamed
    beamed = parse_text('title: Beam\nkey: C\ntime: 4/4\nbpm: 120\nnotes:\n| 1/2 2/2 3/2 4/2 5 6 |\n')
    im_b, hits_b = render_score(beamed, bars_per_row=1, width=1000)
    b_centers = [int(round((box[0] + box[2]) / 2.0)) for _, _, box in hits_b]
    y_beam = 184 + 92  # row 0 top=184, first underline y=92
    paper_rgb = im_b.getpixel((10, 10))
    # Midpoint between note 1 and note 2 (same beat 0) should be inked by the horizontal beam
    mid_beat0 = (b_centers[0] + b_centers[1]) // 2
    assert im_b.getpixel((mid_beat0, y_beam)) != paper_rgb
    # Midpoint between note 2 (beat 0) and note 3 (beat 1) should be a clean paper gap
    mid_boundary = (b_centers[1] + b_centers[2]) // 2
    assert im_b.getpixel((mid_boundary, y_beam)) == paper_rgb
    # Midpoint between note 3 and note 4 (same beat 1) should be inked
    mid_beat1 = (b_centers[2] + b_centers[3]) // 2
    assert im_b.getpixel((mid_beat1, y_beam)) != paper_rgb

    # 4. Prolongation dashes for 4-beat note (| 1 - - - |) render ink at dash line y=184+67
    long_note = parse_text('title: Dash\nkey: C\ntime: 4/4\nbpm: 120\nnotes:\n| 1 - - - |\n')
    im_d, hits_d = render_score(long_note, bars_per_row=1, width=1000)
    note_right = int(round(hits_d[0][2][2]))
    y_dash = 184 + 67
    dash_ink_pixels = sum(
        1 for x in range(note_right + 10, 1000 - 68 - 10)
        if im_d.getpixel((x, y_dash)) != paper_rgb
    )
    assert dash_ink_pixels >= 30  # 3 crisp dashes to the right of note 1


def test_qt_measure_polish_controls_smoke(monkeypatch):
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    pytest.importorskip('PySide6')
    from PySide6.QtWidgets import QApplication
    from melody_notation.qt_gui import AudioTranscribeDialog, ScoreEditor

    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr('melody_notation.qt_piano.MidiInputRouter.set_active', lambda *_: None)

    score = parse_text('title: QtPolish\nkey: C\ntime: 4/4\nbpm: 120\nnotes:\n| 1 2 3 4 |\n')
    editor = ScoreEditor(score)
    try:
        # Bars-per-row dropdown includes Auto ('自动', 0)
        assert editor.bars.findData(0) >= 0
        editor.bars.setCurrentIndex(editor.bars.findData(0))
        assert editor.bars_per_row == 0

        # Beat progress label reflects bar 1
        assert '第 1 小节: 4 / 4 拍' in editor.beat_status_label.text()

        # Quick '+ 添加音符' uses smart_add_note -> starts bar 2 instead of overfilling bar 1
        editor.smart_add_note()
        assert len(editor.score.measures) == 2
        assert editor.selected_note == (2, 1)
        assert '第 2 小节: 1 / 4 拍' in editor.beat_status_label.text()
        editor.undo()
        assert len(editor.score.measures) == 1

        # Reflow fixes an overfull bar and is undoable
        overfull = parse_text('title: QtPolish\nkey: C\ntime: 4/4\nbpm: 120\nnotes:\n| 1 2 3 4 5 |\n', strict=False)
        editor.set_model(overfull, record=False)
        editor.reflow_score()
        assert editor.score.validate(strict=True) == []
        assert len(editor.score.measures) == 2
        editor.undo()
        assert len(editor.score.measures) == 1 and len(editor.score.measures[0]) == 5

        # Piano keyboard panel keeps 3 sections & exposes quantization grid defaulting to 0.5
        panel = editor.keyboard_panel
        assert len(panel.toolbar._sections) == 3
        assert panel.recording_quantum() == 0.5
        assert editor.start_recording() is True
        assert editor._record_session.quantum == 0.5
        editor.finish_recording()
    finally:
        editor.set_input_active(False)
        editor.close()

    dlg = AudioTranscribeDialog(theme='light', language='zh')
    try:
        assert dlg.quantum_select.currentData() == 0.5
        assert [dlg.quantum_select.itemData(i) for i in range(dlg.quantum_select.count())] == [0.5, 0.25, 0.125]
    finally:
        dlg.close()
