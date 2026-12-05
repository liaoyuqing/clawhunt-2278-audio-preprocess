# ip.preprocess_audio — 录音预处理 worker（转码 / EBU R128 归一 / 静音切块）

异步任务 `ip.preprocess_audio(audio_file_id)` 的可运行实现：把任意可解码的录音转成
16kHz 单声道 16bit PCM，按 EBU R128 归一到 -16 LUFS，用能量阈值找静音点并在静音处切块
（每块 ≤ 10 分钟；找不到静音点就 10 分钟硬切并留 2 秒重叠），最后输出 `chunks.json` 块清单。

全程本地处理：只用 ffmpeg/ffprobe 子进程与标准库，不调用任何外部在线服务，不引入向境外发送数据的 SDK。

## 仓库与交付提交

| 项 | 值 |
| --- | --- |
| 仓库 | https://github.com/liaoyuqing/clawhunt-2278-audio-preprocess （公开，匿名可读） |
| 分支 | main |
| 实现提交 | `d0721c4886c11fb63486857a30ff880cc1236999`（实现、测试、依赖声明与 docs/checks 全部证据都在这一提交内） |
| 最新 HEAD | 见仓库 commits 页；其后只有 README 表格与脚本健壮性修订的提交 |
| 匿名入口 | 打包下载 https://codeload.github.com/liaoyuqing/clawhunt-2278-audio-preprocess/tar.gz/refs/heads/main 、README https://raw.githubusercontent.com/liaoyuqing/clawhunt-2278-audio-preprocess/main/README.md |

## 依赖

| 类别 | 要求 | 说明 |
| --- | --- | --- |
| Python | 3.11+ | 只用标准库；`numpy` 为可选加速项，缺失时静音检测自动退回纯 Python |
| ffmpeg / ffprobe | 5.x 及以上（需含 `loudnorm` 滤镜与 `pcm_s16le` 编码器） | 路径从环境变量 `IP_AUDIO_FFMPEG` / `IP_AUDIO_FFPROBE` 读取，默认走 PATH |
| 开发依赖 | `pytest>=8` | 仅测试用 |

安装（运行期无第三方依赖，装上只为拿到命令行入口）：

```
python -m pip install -e .
python -m pip install -r requirements-dev.txt
```

## 快速运行

生成虚构样例（纯 lavfi 正弦 + 数字静音，不含任何真实录音）：

```
python scripts/make_sample_audio.py --out var/samples/sample_60min.mp3 --plan-json docs/checks/sample-plan.json
```

跑一次预处理：

```
python -m ip_audio.cli --audio-id demo-001 --source var/samples/sample_60min.mp3
```

输出是 JSON 结果（含 `chunks` 数组与 `manifest_key`），块文件与 `chunks.json` 落在
`IP_AUDIO_OUTPUT_ROOT`（默认 `./var/ip-audio-out`）下：

```
ip/audio/<audio_file_id>/chunks/chunk_000.wav
ip/audio/<audio_file_id>/chunks.json
```

## 测试

一条命令跑完全部本地检查（Windows PowerShell 5.1 与 PowerShell 7 均可）：

```
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/run_checks.ps1
```

它依次执行 pytest、生成 60 分钟样例、跑 AC 验收脚本、导出每块 ffprobe 报告、跑失败路径证据，
所有产物落在 `docs/checks/`。也可以分开跑：

```
python -m pytest -q
python scripts/check_acceptance.py --sample var/samples/sample_60min.mp3
python scripts/check_errors.py
python scripts/ffprobe_report.py --output-root var/acceptance-out --out docs/checks/ffprobe-report.txt
```

## 目录结构

```
src/ip_audio/
  config.py     运行参数（-16 LUFS、-40dB、0.5s、10 分钟、2 秒重叠、30 分钟超时），全部可由 IP_AUDIO_* 环境变量覆盖
  errors.py     FFMPEG_TIMEOUT / DECODE_ERROR / STORAGE_ERROR 三个错误码与 retryable 语义
  ffmpeg.py     ffmpeg/ffprobe 子进程封装（超时强杀、stderr 解析、WAV 读取、按毫秒截段）
  loudness.py   两遍 loudnorm：先测量再线性归一；测量不可用时退回动态模式
  silence.py    能量阈值静音检测（20ms 帧 RMS，纯函数，numpy 可选加速）
  chunking.py   切块规划（静音点优先、10 分钟硬切 + 2 秒重叠，纯函数）
  storage.py    本地对象存储 mock：storage_key 与磁盘路径映射
  task.py       ip.preprocess_audio 主体：隔离目录、编排、每块复检、chunks.json
  worker.py     进程内队列 worker（可替换成 RQ/Celery/ARQ）
  cli.py        命令行入口
scripts/
  make_sample_audio.py  虚构样例生成（lavfi）
  check_acceptance.py   AC1 + AC2 断言脚本
  check_errors.py       AC3 失败路径证据脚本
  ffprobe_report.py     每块 ffprobe 实测表格
  run_checks.ps1        一条命令跑全部检查
tests/
  test_silence.py   静音检测单测（阈值/最短静音/末尾静音/RMS 精度）
  test_chunking.py  切块规划单测（硬切、静音切、窗口选择、边界）
  test_errors.py    AC3：错误码、retryable、隔离目录清理
  test_pipeline.py  真实 ffmpeg 端到端（格式、响度、清单字段）
  test_worker.py    worker 包装与临时目录
  fake/fake_ffmpeg.py 测试替身（注入超时/失败）
```

## 参数与行为

| 参数 | 默认 | 环境变量 |
| --- | --- | --- |
| 采样率 / 声道 / 位深 | 16000 Hz / 1 / 16bit PCM | `IP_AUDIO_SAMPLE_RATE` |
| 目标响度 | -16 LUFS（真峰值 -1.5 dBTP，LRA 11） | `IP_AUDIO_TARGET_LUFS` |
| 静音阈值 | -40 dBFS | `IP_AUDIO_SILENCE_THRESHOLD_DB` |
| 最短静音 | 500 ms | `IP_AUDIO_MIN_SILENCE_MS` |
| 单块上限 | 600000 ms | `IP_AUDIO_MAX_CHUNK_MS` |
| 硬切重叠 | 2000 ms | `IP_AUDIO_OVERLAP_MS` |
| 单次 ffmpeg 超时 | 1800 秒 | `IP_AUDIO_FFMPEG_TIMEOUT_S` |

切块规则（`src/ip_audio/chunking.py`）：每次在窗口 `[cursor + min_chunk_ms, cursor + max_chunk_ms]`
里选最靠后的静音中点下刀，下一块从切点开始，因此静音切是首尾相接（重叠 0）；
窗口内无可用静音点时在 `cursor + max_chunk_ms` 处硬切并标记 `is_hard_cut=true`，
下一块从 `cut - overlap_ms` 开始，形成不超过 2 秒的重叠。

`chunks.json` 字段：`chunk_no`、`start_ms`、`end_ms`、`storage_key`、`is_hard_cut`，
另有 `audio_file_id`、`task_id`、`total_ms`、`sample_rate`、`channels`、`loudness` 便于下游核对。

## 错误码与重试

| 错误码 | 触发 | retryable |
| --- | --- | --- |
| `FFMPEG_TIMEOUT` | 单次 ffmpeg/ffprobe 超过 30 分钟被强制结束 | 是 |
| `DECODE_ERROR` | 源文件不可解码、无音轨、时长读不出、块格式或时长与计划不符 | 否 |
| `STORAGE_ERROR` | 源文件缺失、storage_key 非法、写盘失败 | 是 |

任务失败统一返回 `status=failed` 且 `error` 里带 `error_code`、`message`、`retryable`、`detail`，
同时 `workdir_cleaned=true`；隔离目录 `<work_root>/tasks/<task_id>/` 在成功与失败时都会删除
（`on_failure=keep` 仅供排查，测试里用它验证目录确实被保留）。

## 与相邻工单的对接点（均为本仓库内的 mock，不依赖外部服务）

| 对接点 | 本仓库实现 | 替换方式 |
| --- | --- | --- |
| 上传/文件服务：`audio_file_id` 到源文件 | `storage.default_source_key()` 约定 `uploads/{audio_file_id}/source.bin` | 换成真实对象存储读取 |
| 对象存储 | `storage.LocalStorage`（本地桶根） | 实现同样的 `put_file`/`get_file`/`write_bytes` 换 S3/OSS |
| 异步队列 | `worker.PreprocessWorker`（进程内 `queue.Queue`） | 生产换 RQ/Celery/ARQ consumer，任务函数 `preprocess_audio` 不变 |
| 任务记录/数据库 | 不依赖数据库；结果是纯 dict（`PreprocessResult.as_dict()`） | 由调用方写回 `ip_audio_task` 表（id/org_id/site_id/status/error_code/retryable） |
| 下游 ASR / 切片索引工单 | 消费 `chunks.json` 里的 `storage_key` | 字段名与顺序已固定，按 `chunk_no` 排序即可 |

本单不做鉴权、不做 HTTP 接口、不连 PostgreSQL/Redis；这些属相邻工单，按接口桩先行。

## 数据与保密

仓库内所有音频均由 `scripts/make_sample_audio.py` 用 ffmpeg lavfi 合成（正弦音 + 数字静音），
不含任何真实录音、人名或企业信息；样例文件不进仓库（`var/` 已忽略），随时可重新生成。
配置与凭据只从环境变量读取，仓库内没有任何密钥。

## 已知限制

1. 响度归一用 EBU R128 的 `loudnorm` 两遍法；极短素材（不到 3 秒）测量不可靠时会退回动态模式，结果的 `mode` 字段可区分。
2. 静音检测是能量阈值法，不做语义 VAD：持续的低电平噪声（如空调底噪高于 -40dB）不会被切成静音点。
3. 重叠只出现在硬切处（需求如此）；静音切点两侧严格首尾相接，不重复音频。
4. `LocalStorage` 是单机实现，未做并发写锁；多 worker 并行请换真实对象存储。
5. 样例音频为合成正弦，响度归一的实测值与真实人声会略有差异，验收以 -16 LUFS ±1 LU 为界。
