# 测试与端到端 Demo 报告

> 日期：2026-12-17
> 环境：macOS 15.7.5（Intel i7-9750H，16GB）、Python 3.13.12、ffmpeg N-92718（含 libx264 + libass subtitles）、无 ffprobe / ExifTool / DJI Studio / 真实素材

---

## 1. 自动化测试

命令（仓库根目录）：

```bash
python -m unittest discover -s tests -p "test_*.py"
```

结果：

```
Ran 96 tests in 5.2s

OK
```

### 1.1 用例分布

| 测试文件 | 用例数 | 覆盖内容 |
|---|---:|---|
| `test_timeline.py` | 16 | 文件名解析（含 Windows 反斜杠路径、非法名拒绝）、时区补齐、时间轴公式、offset 偏移与往返、`compute_clock_offset` 反推、`map_span_to_clip` 正常/夹取/越界/零长报错、`format_hms` |
| `test_archive.py` | 10 | 10 天 132 趟快照、`chronological_runs` 不污染原数据、趟序号映射、越界报错、`find_nearest_run` 容差、明细列举、`segment_spans` 连续性与末段结束=趟开始+时长、异常分段兜底、`build_index` |
| `test_selector.py` | 14 | 分段展开（4 段 + 时长 50/35/34/38.36s）、遥测只含真实字段（断言无 `edge_angle_series` 等虚构键）、整趟回退、highlights 排序、highlights 分数不受 diagnosis 影响（回归）、过滤/截断/时间排序、diagnosis 过滤与 issue 过滤、确定性、参数校验、混合明细构建 |
| `test_manifest.py` | 10 | 清单合法性与时间边界（s02 = 85→119s）、diagnosis 清单、offset 平移、时长夹取、负起点 warning、无候选报错、整趟回退 clip_id、`validate_manifest` 6 类错误、读写往返、坏 JSON/坏 schema 报错 |
| `test_hud.py` | 10 | `ass_time`、`ass_escape`、HUD 行只读真实字段、缺失字段跳过不编造、节奏为 0 省略、诊断标题优先、ASS 结构/字体/事件条数、默认时长、非正时长报错、UTF-8 落盘 |
| `test_ffmpeg_cmd.py` | 10 | `-ss/-t` 位于 `-i` 之前、`subtitles` 只传文件名、非法区间报错、concat 流复制/重编码、ffconcat 引号与单引号转义、Duration 解析、二进制探测与缺失文件降级 |
| `test_render.py` | 9 | 素材解析优先级（绝对路径 / source-root / 清单目录 / 回退目录）、dry-run 命令条数=片段数+1、命令内容（`subtitles=hud_00.ass`、concat）、`--no-hud`、非法清单、缺 ffmpeg / 缺素材报错 |
| `test_cli.py` | 13 | `days`/`day`/`env-check`/`timestamp`（含锚点反推 25.0s、只给一半锚点报 2）、`plan` + `validate`、整趟回退（第 8 趟 → `-r08-run`）、diagnosis 模式、offset+duration、校验失败返回 2、`render --dry-run` |
| `test_e2e_render.py` | 4 | **真实 ffmpeg 渲染**（无 ffmpeg 自动跳过）：合成 130s/320x180 素材，2 段带 HUD 裁剪 + concat（产物时长 69s±1.5s、中间 `clip_*.mp4/hud_*.ass/concat.txt` 齐全、ASS 含 `IQ 117`）、无 HUD 渲染（34s）、相对文件名素材解析 |
| **合计** | **96** | 其中 4 条需要带 libx264+subtitles 的 ffmpeg，其余 92 条纯 Python |

### 1.2 测试发现并修复的问题（真实记录）

| 问题 | 发现方式 | 修复 |
|---|---|---|
| **highlights 模式下带 diagnosis 的分段拿到 1000 量纲分数**，导致 IQ 110 的分段排到 IQ 117 前面 | `plan 2026-12-15 --run-index 7` 首次运行，输出顺序 s01(383.00) > s02(119.79) 明显异常 | `selector.score_for(cand, mode)`：分数由模式决定；新增回归测试 `test_highlights_unaffected_by_diagnosis_presence` |
| 子命令后的 `--archive-root` 位置不兼容（只能写在子命令后） | `test_cli` 全部报 `invalid choice` | 顶层与子命令同时声明，子命令用 `default=SUPPRESS` 避免覆盖，两种位置都可用 |
| Windows 反斜杠路径在 macOS 上无法解析文件名 | `test_parse_osv_and_mp4_names` 失败 | `parse_camera_filename` 改用正则按 `\` 与 `/` 切分（跨平台一致） |
| ffconcat 路径含单引号 | 用真实 ffmpeg 实测 `it's here` 目录：`'\''` 转义可被正确解析（2 段拼接 2.00s 成功） | 保留实现并写成单测 |
| macOS 临时目录 `/var` → `/private/var` 软链导致路径断言不等 | `test_render` 失败 | 测试改为比较 `resolve()` 后的路径 |
| Windows 上 `test_absolute_path_returned_as_is` 失败：用例写死 POSIX 路径 `/some/abs/video.mp4`，Windows 下不是绝对路径 | Windows 实机首跑 95/96（6 条 ffmpeg 用例被跳过） | 测试改用 `Path(Path.cwd().anchor) / "some" / "abs" / "video.mp4"`，两平台均为绝对路径 |

---

## 2. 端到端 Demo（无真实素材时的完整链路）

### 2.1 命令与输出

```bash
python snowboard.py demo
```

```
素材（合成）：out/demo/CAM_20261215121850_0001_D.test.mp4
清单：out/demo/demo_manifest_2026-12-15_r07.json
清单：2026-12-15  模式=highlights  片段数=3
素材：out/demo/CAM_20261215121850_0001_D.test.mp4  开拍=2026-12-15T12:18:50+08:00  clock_offset=0.0s  时长=170.02
  - 2026-12-15-r07-s02  [85.00s → 119.00s] (34.0s)  IQ=117  立刃=41.4° 速度=36.1km/h  highlights: iq=117 score=119.79
  - 2026-12-15-r07-s01  [50.00s → 85.00s] (35.0s)  IQ=110  立刃=37.3° 速度=26.0km/h  highlights: iq=110 score=112.39
  - 2026-12-15-r07-s03  [119.00s → 157.36s] (38.4s)  IQ=109  立刃=51.1° 速度=36.1km/h  highlights: iq=109 score=112.28
成片：out/demo/demo_highlights_2026-12-15_r07.mp4  片段数=3  总时长=107.4s
```

耗时：约 12 秒（含合成 170s 测试视频 + 3 段 HUD 重编码 + 拼接）。

### 2.2 产物

| 文件 | 大小 | 说明 |
|---|---:|---|
| `out/demo/CAM_20261215121850_0001_D.test.mp4` | 38.5 MB | 合成素材：testsrc2 960x540@15fps + 440Hz 正弦音，170s（可重复生成，不入库） |
| `out/demo/demo_manifest_2026-12-15_r07.json` | 6.0 KB | 剪辑清单 v1（3 个片段） |
| `out/demo/demo_highlights_2026-12-15_r07.mp4` | 14.1 MB | **成片**：h264 960x540@15fps + AAC，时长 **107.45s**（预期 107.36s，帧对齐误差 0.09s） |

`out/` 已在 `.gitignore` 中（成片与素材不入库；Windows 上运行 `demo` 可一键复现）。

### 2.3 时间轴正确性核对（第 7 趟，2026-12-15）

| 分段 | Heygo 起始 | 推算结束 | 视频内区间（相对 12:18:50 开拍） | 选中 | IQ |
|---|---|---|---|---|---:|
| seg 0 | 12:18:50 | 12:19:40 (下段起点) | 0 → 50s | 否（IQ 92 < 100） | 92 |
| seg 1 | 12:19:40 | 12:20:15 | 50 → 85s | ✅ 第 2 | 110 |
| seg 2 | 12:20:15 | 12:20:49 | 85 → 119s | ✅ 第 1 | 117 |
| seg 3 | 12:20:49 | 12:21:27.36 (= 趟开始 + 157.36s) | 119 → 157.36s | ✅ 第 3 | 109 |

清单片段顺序按精彩度分数降序：s02(119.79) → s01(112.39) → s03(112.28)。

### 2.4 HUD 人工目检

抽帧检查成片（`ffmpeg -ss 5 -frames:v 1`）确认画面左上角叠加：

```
2026-12-15 · 第7趟 · 第3段 · IQ 117
立刃 41.4° · 速度 36.1 km/h · 11 弯 · 节奏 19.3/min
时机 118 · 施压 102 · 流畅 116 · 一致 99
                （底部）弯里的立刃有起色了，这一段滑得舒展又尽兴
```

四个数字与归档 `2026-12-15/runs/073ed983-….json` 的 `segments[2]` 完全一致；

- `第3段` = `segment_index 2 + 1`（按 Heygo 展示习惯 1 起）；
- 副标题来自 `segments[2].highlight.headline`（真实字段）。
- 已知局限：HUD 固定在左上/左下，若原视频左上角有 DJI 水印会重叠（后续可加位置参数）。

### 2.5 其他已验证的 CLI 行为

| 命令 | 结果 |
|---|---|
| `snowboard.py days` | 10 个雪日 / 132 趟列表（趟数、最佳 IQ、明细数、摘要） |
| `snowboard.py day 2026-12-15` | 17 趟明细表，含起止时间、时长、IQ、立刃、速度、弯数、是否归档明细 |
| `snowboard.py env-check` | 硬件 / 工具 / 归档三段报告；`--json` 机器可读 |
| `snowboard.py timestamp --source CAM_20261215121850_0001_D.panorama.4K.mp4 --anchor-video-s 32 --anchor-heygo-time 2026-12-15T12:18:57+08:00` | `recording_start=2026-12-15T12:18:50+08:00`、`computed_clock_offset_s=25.0` |
| `snowboard.py plan 2026-12-15 --run-index 7 …` | highlights 3 段（见上）；`--mode diagnosis` 2 段（s00 0→50s、s01 50→85s） |
| `snowboard.py plan 2026-12-15 --run-index 8 …` | 无明细 → 整趟回退 `2026-12-15-r08-run`，warning 说明 |
| `snowboard.py render … --dry-run` | 打印 3 条裁剪命令 + 1 条 concat 命令，不落盘 |

---

## 3. 未覆盖 / 待真实验证

| 项 | 状态 | 原因 |
|---|---|---|
| 真实 Osmo 360 `.OSV` / DJI Studio 导出 MP4 | ⛔ 未测 | 无素材（M0 阻塞项 B1） |
| 真实相机时钟偏移量 | ⛔ 未知 | 需上面素材 + 人工锚点 |
| Windows 实机运行 | ✅ 已测（2026-12-17，Win11 + RTX 4060 Ti + FFmpeg 9.1 full build） | 96 条全过（含 4 条真实 ffmpeg e2e）；`demo` 正常出片 `out\demo\demo_highlights_2026-12-15_r07.mp4`（107.42s / h264 960x540@15fps + AAC / 15 MB），抽帧确认 HUD 中文渲染正常；修复 1 条 POSIX 路径断言 |
| ffprobe 容器探测分支 | ⚠️ macOS 仅代码路径；Windows 已实测 | Windows 装 FFmpeg 后自带 ffprobe，`demo` 探测到素材时长 170.0s（正常走 ffprobe 分支） |
| 全景 4K 大文件性能 | ⚠️ 未测 | 合成素材为 960x540；预计 4K 10-bit 素材重编码耗时线性放大，可用 `--preset ultrafast --crf 23` 或后续接 NVENC |
| concat 流复制失败回退重编码 | ⚠️ 仅代码路径 | 同参数片段通常复制成功；失败分支有 warning 与重编码命令 |
