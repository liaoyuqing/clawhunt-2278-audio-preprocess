"""切块规划单测：只算时长，不碰磁盘。"""

from __future__ import annotations

from dataclasses import replace

import pytest

from ip_audio.chunking import plan_chunks
from ip_audio.config import PreprocessConfig
from ip_audio.silence import SilenceInterval

MIN = 60 * 1000


def test_short_audio_single_chunk() -> None:
    plans = plan_chunks(5 * MIN, [], PreprocessConfig())
    assert len(plans) == 1
    assert plans[0].start_ms == 0 and plans[0].end_ms == 5 * MIN
    assert plans[0].is_hard_cut is False


def test_hard_cut_when_no_silence() -> None:
    cfg = PreprocessConfig()
    plans = plan_chunks(21 * MIN, [], cfg)
    assert [p.chunk_no for p in plans] == [0, 1, 2]
    assert plans[0].duration_ms == 10 * MIN
    assert plans[1].start_ms == 10 * MIN - cfg.overlap_ms
    assert plans[1].duration_ms == 10 * MIN
    for prev, cur in zip(plans, plans[1:]):
        gap = cur.start_ms - prev.end_ms
        assert gap <= 0 and -gap <= cfg.overlap_ms
    assert plans[-1].end_ms == 21 * MIN
    assert plans[-1].duration_ms <= cfg.max_chunk_ms


def test_hard_cut_flags_only_the_boundary_chunk() -> None:
    cfg = PreprocessConfig()
    plans = plan_chunks(31 * MIN, [], cfg)
    assert [p.is_hard_cut for p in plans] == [True, True, True, False]
    assert plans[-1].end_ms == 31 * MIN


def test_silence_cut_is_butt_joined() -> None:
    cfg = PreprocessConfig()
    silences = [SilenceInterval(9 * MIN, 9 * MIN + 2000), SilenceInterval(18 * MIN, 18 * MIN + 2000)]
    plans = plan_chunks(27 * MIN, silences, cfg)
    assert len(plans) == 3
    for prev, cur in zip(plans, plans[1:]):
        assert cur.start_ms == prev.end_ms
    assert all(p.is_hard_cut is False for p in plans)


def test_prefers_latest_silence_inside_window() -> None:
    cfg = PreprocessConfig()
    silences = [
        SilenceInterval(2 * MIN, 2 * MIN + 1000),
        SilenceInterval(8 * MIN, 8 * MIN + 1000),
        SilenceInterval(9 * MIN + 500, 9 * MIN + 2500),
    ]
    plans = plan_chunks(20 * MIN, silences, cfg)
    assert plans[0].end_ms == 9 * MIN + 1500


def test_overlap_must_be_smaller_than_max_chunk() -> None:
    cfg = replace(PreprocessConfig(), max_chunk_ms=1000, overlap_ms=1000)
    with pytest.raises(ValueError):
        plan_chunks(5000, [], cfg)


def test_zero_total_returns_empty() -> None:
    assert plan_chunks(0, [], PreprocessConfig()) == []


def test_no_chunk_exceeds_max_with_mixed_cuts() -> None:
    cfg = PreprocessConfig()
    silences = [SilenceInterval(6 * MIN, 6 * MIN + 2000), SilenceInterval(21 * MIN, 21 * MIN + 2000)]
    plans = plan_chunks(33 * MIN + 20 * 1000, silences, cfg)
    assert plans[0].start_ms == 0 and plans[-1].end_ms == 33 * MIN + 20 * 1000
    for plan in plans:
        assert plan.duration_ms <= cfg.max_chunk_ms
    assert any(p.is_hard_cut for p in plans)
