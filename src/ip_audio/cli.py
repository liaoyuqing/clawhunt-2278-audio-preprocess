"""命令行入口：本地跑一次预处理，便于演示与验收。

    python -m ip_audio.cli --audio-id demo-001 --source samples/sample_60min.mp3

源文件也可以用 --source-key 指到输出的存储根里；默认把样例文件先落到存储根下的
uploads/{audio_file_id}/source.bin，再走正常任务路径，保证与线上流程一致。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from .config import PreprocessConfig
from .errors import StorageError
from .storage import LocalStorage, default_source_key
from .task import preprocess_audio


def _stage_source(source: Path, store: LocalStorage, audio_file_id: str) -> str:
    key = default_source_key(audio_file_id)
    dst = store.ensure_parent(key)
    try:
        shutil.copyfile(source, dst)
    except OSError as exc:
        raise StorageError("无法把源文件放入存储根", str(exc)) from exc
    return key


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ip.preprocess_audio 本地执行器")
    parser.add_argument("--audio-id", required=True, help="音频文件 id（虚构值即可）")
    parser.add_argument("--source", help="本地源音频路径")
    parser.add_argument("--source-key", help="已存在于存储根的源文件 key")
    parser.add_argument("--work-root", default=None, help="临时目录根")
    parser.add_argument("--output-root", default=None, help="输出存储根")
    parser.add_argument("--max-chunk-ms", type=int, default=None, help="覆盖单块上限（毫秒）")
    parser.add_argument("--silence-db", type=float, default=None, help="覆盖静音阈值（dB）")
    parser.add_argument("--min-silence-ms", type=int, default=None, help="覆盖最短静音（毫秒）")
    parser.add_argument("--json-out", default=None, help="把结果 JSON 另存一份")
    args = parser.parse_args(argv)

    if not args.source and not args.source_key:
        parser.error("必须给出 --source 或 --source-key")

    base = PreprocessConfig.from_env()
    overrides: dict = {}
    if args.work_root:
        overrides["work_root"] = Path(args.work_root)
    if args.output_root:
        overrides["output_root"] = Path(args.output_root)
    if args.max_chunk_ms:
        overrides["max_chunk_ms"] = args.max_chunk_ms
    if args.silence_db is not None:
        overrides["silence_threshold_db"] = args.silence_db
    if args.min_silence_ms:
        overrides["min_silence_ms"] = args.min_silence_ms
    config = base
    if overrides:
        from dataclasses import replace

        config = replace(base, **overrides)

    store = LocalStorage(config.output_root)
    key = args.source_key
    if args.source:
        key = _stage_source(Path(args.source), store, args.audio_id)

    result = preprocess_audio(args.audio_id, store, config, source_key=key)
    payload = result.as_dict()
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    print(text)
    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(text + "\n", encoding="utf-8")
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
