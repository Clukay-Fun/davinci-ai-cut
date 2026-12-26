# V1 清理与核验记录

这里是归档前的历史运行输出，已隐藏临时目录、设备名和本机路径。`<REPO>` 表示当时的仓库根目录。清理处置、重复组和待确认原因可在[同一张清单](../../V1-cleanup-inventory.csv)中筛选。

## 清理前的规划基线

### v1-checks-txt

原文件 `V1-checks.txt`

```text
Local HEAD = origin/main = 8661b77bb382f8fd73fb624ad88bcc3c567f0649
Read-only source. Each check runs on a temporary git archive. The opt-in real model test stays disabled.
$ python -B -c import sys, davinci_ai_cut as m; print(sys.version, m.__file__)
 3.12.13 (main, Mar 25 2026, 03:16:06) [Clang 22.1.1 ] <V1_SNAPSHOT>/src/davinci_ai_cut/__init__.py
  Exit: 0
$ python -B -m pytest -p no:cacheprovider -ra
 ============================= test session starts ==============================
platform darwin -- Python 3.12.13, pytest-9.2.0, pluggy-1.7.0
rootdir: <V1_SNAPSHOT>
configfile: pyproject.toml
testpaths: tests
collected 277 items

tests/test_cover_extract.py ....................                         [  7%]
tests/test_edit_pipeline.py .......                                      [  9%]
tests/test_fcpxml_builder.py ......................                      [ 17%]
tests/test_reference_analyze.py ..............                           [ 22%]
tests/test_review_captions.py ............                               [ 27%]
tests/test_review_temporal.py ...                                        [ 28%]
tests/test_silence_report.py .................................           [ 40%]
tests/test_subtitle_align.py ........................................... [ 55%]
..                                                                       [ 56%]
tests/test_time_math.py ...................................              [ 68%]
tests/test_video_probe.py ..............................                 [ 79%]
tests/test_video_review.py ..........                                    [ 83%]
tests/test_video_transcribe_audio.py .......                             [ 85%]
tests/test_video_transcribe_engine_and_cli.py .........s                 [ 89%]
tests/test_video_transcribe_regions.py .............                     [ 94%]
tests/test_video_transcribe_time_mapping.py ................             [100%]

=========================== short test summary info ============================
SKIPPED [1] tests/test_video_transcribe_engine_and_cli.py:741: 显式真实模型集成测试默认关闭（需设置 DAVINCI_AI_CUT_REAL_MODEL_TEST=1）
======================= 276 passed, 1 skipped in 11.42s ========================
  Exit: 0
$ ruff check --no-cache .
 All checks passed!
  Exit: 0
$ ruff format --check --no-cache .
 70 files already formatted
  Exit: 0
```

## 清理与复原演练

### size-before-json

原文件 `evidence/v1/size-before.json`

```text
{
  "time": "2026-12-26T23:29:18.408785+08:00",
  "files": 338,
  "links": 0,
  "paths": 338,
  "directories": 40,
  "logical_bytes": 163456587,
  "allocated_file_bytes": 164212736,
  "du_kib": 160364,
  "free_bytes": 33025060864
}
```

### size-after-json

原文件 `evidence/v1/size-after.json`

```text
{
  "time": "2026-12-26T23:29:18.542593+08:00",
  "files": 319,
  "links": 9,
  "paths": 328,
  "directories": 39,
  "logical_bytes": 106650149,
  "allocated_file_bytes": 107368448,
  "du_kib": 104852,
  "free_bytes": 33082208256
}
```

### cleanup-txt

原文件 `evidence/v1/cleanup.txt`

```text
before {'time': '2026-12-26T23:29:18.408785+08:00', 'files': 338, 'links': 0, 'paths': 338, 'directories': 40, 'logical_bytes': 163456587, 'allocated_file_bytes': 164212736, 'du_kib': 160364, 'free_bytes': 33025060864}
planned Counter({'保留': 319, '删除冗余副本': 10, '归并并保留相对软链接': 9}) 56806438
after {'time': '2026-12-26T23:29:18.542593+08:00', 'files': 319, 'links': 9, 'paths': 328, 'directories': 39, 'logical_bytes': 106650149, 'allocated_file_bytes': 107368448, 'du_kib': 104852, 'free_bytes': 33082208256}
V1 path records 338 {'保留': 319, '删除冗余副本': 10, '归并并保留相对软链接': 9}
Retained regular files 319 unique SHA256 302
Verified historical hash records 56 of 56
Verified original cover candidates 15 of 15
Report links unchanged 88 pre-existing missing 0
Current files not in original inventory 0
```

### recovery-check-txt

原文件 `evidence/v1/recovery-check.txt`

```text
Verified 19 reconstructible copies
Restored 19 independent copies in workspace/verify-recovery-<ID>
Independent file hashes verified 19/19
Removed only new recovery-check copies and their empty temporary directories.
```

## 清理前后 Git 与测试

### git-before-txt

原文件 `evidence/v1/git-before.txt`

```text
Sat Dec 26 23:29:16 CST 2026
## main...origin/main
8661b77bb382f8fd73fb624ad88bcc3c567f0649
refs/heads/main 8661b77bb382f8fd73fb624ad88bcc3c567f0649
refs/remotes/origin/HEAD 8661b77bb382f8fd73fb624ad88bcc3c567f0649
refs/remotes/origin/main 8661b77bb382f8fd73fb624ad88bcc3c567f0649
8661b77bb382f8fd73fb624ad88bcc3c567f0649	refs/heads/main
git branch --all --no-merged main
<REPO> 8661b77 [main]
160364	workspace
```

### git-after-txt

原文件 `evidence/v1/git-after.txt`

```text
Sat Dec 26 23:29:58 CST 2026
## main...origin/main
!! .venv/
!! workspace/
8661b77bb382f8fd73fb624ad88bcc3c567f0649
8661b77bb382f8fd73fb624ad88bcc3c567f0649
refs/heads/main 8661b77bb382f8fd73fb624ad88bcc3c567f0649
refs/remotes/origin/HEAD 8661b77bb382f8fd73fb624ad88bcc3c567f0649
refs/remotes/origin/main 8661b77bb382f8fd73fb624ad88bcc3c567f0649
8661b77bb382f8fd73fb624ad88bcc3c567f0649	refs/heads/main
git branch --all --no-merged main
git rev-list --left-right --count main...origin/main
0	0
git --no-optional-locks diff --exit-code HEAD
<REPO> 8661b77 [main]
104852	workspace
caches outside .venv and .git
cache scan complete
```

### tests-txt

原文件 `evidence/v1/tests.txt`

```text
Sat Dec 26 23:29:30 CST 2026
PYTHONDONTWRITEBYTECODE=1 UV_OFFLINE=1
$ uv run --locked --no-sync pytest -p no:cacheprovider -ra
============================= test session starts ==============================
platform darwin -- Python 3.12.13, pytest-9.2.0, pluggy-1.7.0
rootdir: <REPO>
configfile: pyproject.toml
testpaths: tests
collected 277 items

tests/test_cover_extract.py ....................                         [  7%]
tests/test_edit_pipeline.py .......                                      [  9%]
tests/test_fcpxml_builder.py ......................                      [ 17%]
tests/test_reference_analyze.py ..............                           [ 22%]
tests/test_review_captions.py ............                               [ 27%]
tests/test_review_temporal.py ...                                        [ 28%]
tests/test_silence_report.py .................................           [ 40%]
tests/test_subtitle_align.py ........................................... [ 55%]
..                                                                       [ 56%]
tests/test_time_math.py ...................................              [ 68%]
tests/test_video_probe.py ..............................                 [ 79%]
tests/test_video_review.py ..........                                    [ 83%]
tests/test_video_transcribe_audio.py .......                             [ 85%]
tests/test_video_transcribe_engine_and_cli.py .........s                 [ 89%]
tests/test_video_transcribe_regions.py .............                     [ 94%]
tests/test_video_transcribe_time_mapping.py ................             [100%]

=========================== short test summary info ============================
SKIPPED [1] tests/test_video_transcribe_engine_and_cli.py:741: 显式真实模型集成测试默认关闭（需设置 DAVINCI_AI_CUT_REAL_MODEL_TEST=1）
======================= 276 passed, 1 skipped in 11.60s ========================
pytest exit: 0
$ uv run --locked --no-sync ruff check --no-cache .
All checks passed!
ruff check exit: 0
$ uv run --locked --no-sync ruff format --check --no-cache .
70 files already formatted
ruff format exit: 0
$ git --no-optional-locks diff --check HEAD
git diff exit: 0
$ git --no-optional-locks diff --cached --check
git diff --cached exit: 0
$ .venv/bin/python -B evidence/v1/verify.py
V1 path records 338 {'保留': 319, '删除冗余副本': 10, '归并并保留相对软链接': 9}
Retained regular files 319 unique SHA256 302
Verified historical hash records 56 of 56
Verified original cover candidates 15 of 15
Report links unchanged 88 pre-existing missing 0
Current files not in original inventory 0
verify exit: 0
Sat Dec 26 23:29:43 CST 2026
```

## 本地预研结束时的状态

### final-state-txt

原文件 `evidence/final-state.txt`

```text
2026-12-27 00:07:00 CST 1798301220
## main...origin/main
8661b77bb382f8fd73fb624ad88bcc3c567f0649
* main
  remotes/origin/HEAD -> origin/main
  remotes/origin/main
0	0
8661b77bb382f8fd73fb624ad88bcc3c567f0649	refs/heads/main
104852	workspace
V1 path records 338 {'保留': 319, '删除冗余副本': 10, '归并并保留相对软链接': 9}
Retained regular files 319 unique SHA256 302
Verified historical hash records 56 of 56
Verified original cover candidates 15 of 15
Report links unchanged 88 pre-existing missing 0
Current files not in original inventory 0
Absent <UTILITY>/V2_Probe_1226.lua
Absent <UTILITY>/V2_Python_1226.py
Absent <LUT_ROOT>/V2_Lab_1226
Resolve is closed
```

### verification-output-txt

原文件 `evidence/verification-output.txt`

```text
V1 original SHA-256 3/3, media copy, 5 cues and 3 segments OK
inputs.sha256 matched 6
research.sha256 matched 277
V2_A 1080x1920 30/1 324 frames 10.800 s, 48 kHz stereo
V2_B 1080x1920 30/1 324 frames 10.800 s, 48 kHz stereo
PackageProof 1080x1920 30/1 324 frames 10.800 s, 48 kHz stereo
SinglePass_324 1080x1920 30/1 324 frames 10.800 s, 48 kHz stereo
A reopen, B package state (except header) OK, 8 TextPlus nodes
B vs reimport SSIM log 324 mean 0.998638 min 0.994128
Matrix references OK {'E': 4, 'B': 26, 'U': 13, 'C': 5}
Skills {'引入后适配': 5, '仅作为知识参考': 17, '与其他 Skill 整合': 7, '不采用': 16, '需要自研补充': 4}
Draft parses as JSON only, not executed
Local Markdown links 215 OK
```
