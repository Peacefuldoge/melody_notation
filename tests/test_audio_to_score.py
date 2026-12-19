"""Tests for offline monophonic audio-to-score (听音识谱) across Core, CLI, and MCP."""
from __future__ import annotations

import importlib
import math
from pathlib import Path
import subprocess
import sys
import types
import wave
import numpy as np
import pytest


def _write_melody_wav(
    wav_path: Path,
    pitches: list[int | None],
    *,
    note_sec: float = 0.5,
    sr: int = 22050,
    amplitude: float = 0.5,
) -> Path:
    """Synthesize a clean monophonic sine+harmonic WAV from MIDI pitches."""
    chunks: list[np.ndarray] = []
    n_samples = int(round(note_sec * sr))
    fade = min(int(0.015 * sr), n_samples // 6)
    for pitch in pitches:
        if pitch is None:
            chunks.append(np.zeros(n_samples, dtype=np.float32))
            continue
        freq = 440.0 * (2.0 ** ((pitch - 69) / 12.0))
        t = np.arange(n_samples, dtype=np.float64) / sr
        sig = (
            0.80 * np.sin(2.0 * math.pi * freq * t)
            + 0.15 * np.sin(4.0 * math.pi * freq * t)
            + 0.05 * np.sin(6.0 * math.pi * freq * t)
        )
        env = np.ones(n_samples, dtype=np.float64)
        if fade > 0:
            env[:fade] = np.linspace(0.0, 1.0, fade)
            env[-fade:] = np.linspace(1.0, 0.0, fade)
        chunks.append((sig * env * amplitude).astype(np.float32))
    audio = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
    pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype('<i2')
    with wave.open(str(wav_path), 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return wav_path


def test_transcribe_c4_d4_e4_g4_wav_to_degrees_1_2_3_5(tmp_path: Path):
    from melody_notation.audio_to_score import transcribe_wav_to_jianpu, transcribe_wav_to_score
    from melody_notation.core import parse_text

    # C4=60, D4=62, E4=64, G4=67 at 120 BPM (0.5s per quarter beat -> 1 bar of 4/4)
    wav_path = _write_melody_wav(tmp_path / 'melody.wav', [60, 62, 64, 67], note_sec=0.5)
    score, info = transcribe_wav_to_score(
        wav_path,
        title='测试旋律',
        key='C',
        bpm=120,
        numerator=4,
        denominator=4,
    )
    assert info['title'] == '测试旋律'
    assert info['key'] == 'C'
    assert info['bpm'] == 120
    assert info['bar_count'] >= 1
    assert info['note_count'] == 4
    assert info['pitch_min'] == 60
    assert info['pitch_max'] == 67
    assert info['confidence'] >= 0.7

    degrees = [n.degree for bar in score.measures for n in bar if n.degree > 0]
    assert degrees == [1, 2, 3, 5]

    # Dict-returning helper matches and produces valid parseable .jianpu text
    result = transcribe_wav_to_jianpu(wav_path, title='测试旋律', key='C', bpm=120)
    assert result['source_text'] == info['source_text']
    reparsed = parse_text(result['source_text'], strict=True)
    reparsed_degrees = [n.degree for bar in reparsed.measures for n in bar if n.degree > 0]
    assert reparsed_degrees == [1, 2, 3, 5]


def test_transcribe_silent_and_too_short_wav_raise(tmp_path: Path):
    from melody_notation.audio_to_score import transcribe_wav_to_jianpu

    silent_wav = _write_melody_wav(tmp_path / 'silent.wav', [None, None], note_sec=0.5)
    with pytest.raises(ValueError, match='音量过低'):
        transcribe_wav_to_jianpu(silent_wav)

    short_wav = _write_melody_wav(tmp_path / 'short.wav', [60], note_sec=0.02)
    with pytest.raises(ValueError, match='时间过短'):
        transcribe_wav_to_jianpu(short_wav)

    with pytest.raises(FileNotFoundError):
        transcribe_wav_to_jianpu(tmp_path / 'missing.wav')


def test_cli_transcribe_audio_subcommand(tmp_path: Path, monkeypatch, capsys):
    from melody_notation import cli
    from melody_notation.core import parse_text

    wav_path = _write_melody_wav(tmp_path / 'scale.wav', [60, 62, 64, 67], note_sec=0.5)
    out_path = tmp_path / 'out' / 'draft.jianpu'
    monkeypatch.setattr(
        sys,
        'argv',
        [
            'melody-notation',
            'transcribe-audio',
            str(wav_path),
            '-o',
            str(out_path),
            '--title',
            'CLI测试',
            '--key',
            'C',
            '--bpm',
            '120',
            '--time',
            '4/4',
        ],
    )
    cli.main()
    captured = capsys.readouterr().out
    assert out_path.is_file()
    assert '4 notes' in captured
    assert 'confidence' in captured
    score = parse_text(out_path.read_text(encoding='utf-8'), strict=True)
    assert score.title == 'CLI测试'
    assert [n.degree for bar in score.measures for n in bar if n.degree > 0] == [1, 2, 3, 5]


@pytest.fixture
def mcp_server_stub(monkeypatch, tmp_path: Path):
    class FakeMCPServer:
        def __init__(self, *a, **kw):
            self.tools = []

        def tool(self):
            def register(fn):
                self.tools.append(fn.__name__)
                return fn
            return register

        def run(self, **kw):
            pass

    mcp_pkg = types.ModuleType('mcp')
    server_pkg = types.ModuleType('mcp.server')
    mcpserver_pkg = types.ModuleType('mcp.server.mcpserver')
    mcpserver_pkg.MCPServer = FakeMCPServer
    monkeypatch.setitem(sys.modules, 'mcp', mcp_pkg)
    monkeypatch.setitem(sys.modules, 'mcp.server', server_pkg)
    monkeypatch.setitem(sys.modules, 'mcp.server.mcpserver', mcpserver_pkg)
    sys.modules.pop('melody_notation.mcp_server', None)
    mod = importlib.import_module('melody_notation.mcp_server')
    mod.ROOT = tmp_path.resolve()
    yield mod
    sys.modules.pop('melody_notation.mcp_server', None)


def test_mcp_transcribe_audio_overwrite_protection(mcp_server_stub, tmp_path: Path):
    from melody_notation.core import parse_text

    _write_melody_wav(tmp_path / 'take.wav', [60, 62, 64, 67], note_sec=0.5)
    assert 'transcribe_audio' in mcp_server_stub.mcp.tools

    # First creation succeeds with overwrite=False
    res = mcp_server_stub.transcribe_audio(
        'take.wav',
        output='drafts/take.jianpu',
        title='MCP听音',
        key='C',
        bpm=120,
        numerator=4,
        denominator=4,
        overwrite=False,
    )
    out_file = tmp_path / 'drafts' / 'take.jianpu'
    assert out_file.is_file()
    assert res['note_count'] == 4
    assert res['bar_count'] >= 1
    assert res['confidence'] >= 0.7

    # Existing file is refused when overwrite=False
    with pytest.raises(FileExistsError):
        mcp_server_stub.transcribe_audio('take.wav', output='drafts/take.jianpu', overwrite=False)

    # Explicit overwrite=True succeeds
    res2 = mcp_server_stub.transcribe_audio(
        'take.wav',
        output='drafts/take.jianpu',
        title='MCP覆盖后',
        overwrite=True,
    )
    assert res2['title'] == 'MCP覆盖后'
    score = parse_text(out_file.read_text(encoding='utf-8'), strict=True)
    assert score.title == 'MCP覆盖后'
    assert [n.degree for bar in score.measures for n in bar if n.degree > 0] == [1, 2, 3, 5]

    # Workspace boundary enforcement
    with pytest.raises(ValueError, match='inside'):
        mcp_server_stub.transcribe_audio('../outside.wav', output='drafts/escape.jianpu')


def test_audio_to_score_does_not_import_pyside6():
    code = (
        "import sys; "
        "import melody_notation.audio_to_score as m; "
        "assert not any(k == 'PySide6' or k.startswith('PySide6.') for k in sys.modules), "
        "'PySide6 must not be imported by audio_to_score'"
    )
    proc = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_qt_audio_transcribe_dialog_and_menu_smoke(tmp_path: Path, monkeypatch):
    import os
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    pytest.importorskip('PySide6')
    from PySide6.QtWidgets import QApplication, QMessageBox
    from melody_notation.qt_gui import AudioTranscribeDialog, MelodyMainWindow

    app = QApplication.instance() or QApplication([])

    # Verify File menu placement right under '图片识谱（Beta）'
    win = MelodyMainWindow()
    try:
        file_menu = win.menuBar().actions()[0].menu()
        texts = [a.text() for a in file_menu.actions() if not a.isSeparator()]
        ocr_idx = texts.index('图片识谱（Beta）')
        assert texts[ocr_idx + 1] == '听音识谱（麦克风 / WAV）'
    finally:
        win.close()

    # Verify AudioTranscribeDialog transcribes WAV in background & handles missing sounddevice
    wav_path = _write_melody_wav(tmp_path / 'qt_melody.wav', [60, 62, 64, 67], note_sec=0.5)
    dlg = AudioTranscribeDialog(theme='light', language='zh', start_dir=tmp_path)
    try:
        assert not dlg.open_button.isEnabled()
        dlg.title_input.setText('Qt听音测试')
        dlg.key_select.setCurrentText('C')
        dlg.bpm_spin.setValue(120)
        dlg.time_select.setCurrentText('4/4')
        dlg._start_transcription(wav_path)

        # Pump Qt event loop until background worker finishes
        import time
        deadline = time.monotonic() + 10.0
        while dlg.result_score is None and time.monotonic() < deadline:
            app.processEvents()
            time.sleep(0.02)

        assert dlg.result_score is not None
        assert dlg.result_info is not None
        assert dlg.open_button.isEnabled()
        assert dlg.result_info['note_count'] == 4
        assert '4 个音符' in dlg.summary_label.text()
        assert 'title: Qt听音测试' in dlg.preview_edit.toPlainText()

        # Graceful error when sounddevice is unavailable
        warnings = []
        monkeypatch.setattr(QMessageBox, 'warning', lambda *a, **kw: warnings.append(a))
        monkeypatch.setitem(sys.modules, 'sounddevice', None)
        dlg.start_recording()
        assert warnings and not dlg._recording
    finally:
        dlg.close()

