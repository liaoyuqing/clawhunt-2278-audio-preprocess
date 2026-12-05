"""切块规划：优先在静音点切，切不动时按 10 分钟硬切并留 2 秒重叠。

纯函数：只吃总时长与静音段列表，不碰磁盘，因此单测能精确断言边界。
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import PreprocessConfig
from .silence import SilenceInterval


@dataclass(frozen=True)
class ChunkPlan:
    chunk_no: int
    start_ms: int
    end_ms: int
    is_hard_cut: bool

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


def plan_chunks(
    total_ms: int,
    silences: list[SilenceInterval],
    config: PreprocessConfig,
) -> list[ChunkPlan]:
    """把 [0, total_ms) 切成若干块。"""
    if total_ms <= 0:
        return []
    max_ms = int(config.max_chunk_ms)
    overlap_ms = int(config.overlap_ms)
    if overlap_ms >= max_ms:
        raise ValueError("overlap_ms 必须小于 max_chunk_ms")
    min_chunk_ms = min(int(config.min_chunk_ms), max_ms // 2)

    mids = sorted(s.mid_ms for s in silences)
    plans: list[ChunkPlan] = []
    cursor = 0
    while total_ms - cursor > max_ms:
        window_end = cursor + max_ms
        lower = cursor + min_chunk_ms
        candidates = [m for m in mids if lower <= m <= window_end]
        if candidates:
            cut_ms = max(candidates)
            plans.append(ChunkPlan(len(plans), cursor, cut_ms, False))
            cursor = cut_ms
        else:
            cut_ms = window_end
            plans.append(ChunkPlan(len(plans), cursor, cut_ms, True))
            cursor = cut_ms - overlap_ms
    plans.append(ChunkPlan(len(plans), cursor, total_ms, False))
    return plans
