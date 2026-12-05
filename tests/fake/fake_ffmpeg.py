"""测试替身：冒充 ffmpeg/ffprobe 的 Python 脚本。

通过环境变量控制行为，用来制造超时、解码失败等异常：
  FAKE_FFMPEG_MODE=fail     → 立刻以退出码 1 结束，stderr 打印模拟的解码错误
  FAKE_FFMPEG_MODE=timeout  → 睡 FAKE_FFMPEG_SLEEP 秒后正常退出（用来触发超时）
  FAKE_FFMPEG_MODE=ok       → 立刻成功退出

替身不产生任何音频数据，只用来验证错误路径，真实链路仍走本机 ffmpeg。
"""

from __future__ import annotations

import os
import sys
import time


def main() -> int:
    mode = os.environ.get("FAKE_FFMPEG_MODE", "fail")
    if mode == "timeout":
        time.sleep(float(os.environ.get("FAKE_FFMPEG_SLEEP", "5")))
        return 0
    if mode == "fail":
        sys.stderr.write("fake-ffmpeg: Invalid data found when processing input\n")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
