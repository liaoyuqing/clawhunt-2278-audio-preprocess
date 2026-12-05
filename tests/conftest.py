"""pytest 公共夹具：把 src 加进 sys.path，并提供临时存储与样例音频。"""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from ip_audio.config import PreprocessConfig  # noqa: E402
from ip_audio.storage import LocalStorage  # noqa: E402


def ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None


needs_ffmpeg = pytest.mark.skipif(not ffmpeg_available(), reason="本机没有 ffmpeg/ffprobe")


@pytest.fixture()
def config(tmp_path: Path) -> PreprocessConfig:
    return replace(
        PreprocessConfig(),
        work_root=tmp_path / "work",
        output_root=tmp_path / "out",
        ffmpeg_timeout_s=120.0,
    )


@pytest.fixture()
def storage(config: PreprocessConfig) -> LocalStorage:
    return LocalStorage(config.output_root)


@pytest.fixture(scope="session")
def tone_wav(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """40 秒：13s 正弦 + 2s 静音 + 12s 正弦 + 2s 静音 + 11s 正弦（44.1k 立体声）。"""
    if not ffmpeg_available():
        pytest.skip("本机没有 ffmpeg")
    path = tmp_path_factory.mktemp("sample") / "tone.wav"
    segments = [
        "sine=frequency=440:duration=13:sample_rate=44100",
        "anullsrc=r=44100:cl=stereo:d=2",
        "sine=frequency=660:duration=12:sample_rate=44100",
        "anullsrc=r=44100:cl=stereo:d=2",
        "sine=frequency=523:duration=11:sample_rate=44100",
    ]
    inputs: list[str] = []
    labels: list[str] = []
    for source in segments:
        inputs += ["-f", "lavfi", "-i", source]
        labels.append("[" + str(len(labels)) + ":a]")
    graph = "".join(labels) + "concat=n=" + str(len(segments)) + ":v=0:a=1,aformat=channel_layouts=stereo[out]"
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-nostdin", "-y",
            *inputs,
            "-filter_complex", graph, "-map", "[out]",
            "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", str(path),
        ],
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )
    return path
