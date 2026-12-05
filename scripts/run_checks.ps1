# 一条命令跑完全部本地检查（Windows PowerShell 5.1 / PowerShell 7 均可）
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/run_checks.ps1
# 产物统一落在 docs/checks/，供交付正文引用。
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Set-Location $root
$env:PYTHONIOENCODING = 'utf-8'

New-Item -ItemType Directory -Force docs/checks | Out-Null

Write-Host '== 1/5 单元 + 集成测试（真实 ffmpeg） =='
python -m pytest -q --junitxml=docs/checks/pytest.xml 2>&1 | Tee-Object docs/checks/pytest.log
if ($LASTEXITCODE -ne 0) { throw "pytest failed: $LASTEXITCODE" }

Write-Host '== 2/5 生成 60 分钟虚构样例 =='
python scripts/make_sample_audio.py --out var/samples/sample_60min.mp3 --plan-json docs/checks/sample-plan.json 2>&1 |
  Tee-Object docs/checks/sample-generation.log | Select-Object -Last 2
if ($LASTEXITCODE -ne 0) { throw "sample generation failed: $LASTEXITCODE" }

Write-Host '== 3/5 验收脚本（AC1 切块 + AC2 格式 + 清理） =='
python scripts/check_acceptance.py --sample var/samples/sample_60min.mp3 2>&1 |
  Tee-Object docs/checks/acceptance-console.log
if ($LASTEXITCODE -ne 0) { throw "acceptance failed: $LASTEXITCODE" }

Write-Host '== 4/5 每个 chunk 的 ffprobe 报告 =='
python scripts/ffprobe_report.py --output-root var/acceptance-out --out docs/checks/ffprobe-report.txt 2>&1 |
  Tee-Object docs/checks/ffprobe-console.log
if ($LASTEXITCODE -ne 0) { throw "ffprobe report failed: $LASTEXITCODE" }

Write-Host '== 5/5 AC3 失败路径证据 =='
python scripts/check_errors.py 2>&1 | Tee-Object docs/checks/ac3-console.log
if ($LASTEXITCODE -ne 0) { throw "error-path check failed: $LASTEXITCODE" }

Write-Host '== 6/6 归一化证据里的本机路径（换成 <repo> 记号，便于公开传播） =='
Get-ChildItem docs/checks -File | Where-Object { $_.Extension -in '.log', '.xml', '.json', '.txt' } | ForEach-Object {
  $text = Get-Content $_.FullName -Raw -Encoding utf8
  $clean = $text -replace [regex]::Escape($root), '<repo>' -replace [regex]::Escape($root.Replace('\', '/')), '<repo>'
  if ($clean -ne $text) { Set-Content $_.FullName -Value $clean -Encoding utf8 -NoNewline }
}

Write-Host 'ALL CHECKS PASSED'