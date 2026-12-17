# HANDOFF · 交接文档

> 给下一位接手开发者 / 下一个会话的 AI。
> 状态日期：2026-12-17 · 仓库 `https://github.com/whq731/Snowboard-AI-Studio` · 分支 `main` · 基线 commit `f0665ff`
> 配套文档：[DESIGN.md](DESIGN.md)（设计）· [README.md](README.md)（用法）· [docs/M0_REPORT.md](docs/M0_REPORT.md)（环境/选型/阻塞）· [docs/WINDOWS_GUIDE.md](docs/WINDOWS_GUIDE.md) · [docs/TEST_REPORT.md](docs/TEST_REPORT.md)
>
> ⚠️ **2026-12-17 更新**：`DESIGN.md` 已替换为 **v1.0 产品设计基线**；新 CLI `python -m snowboard`（根目录 `snowboard/` 包）已实现 M1/M2，实测与阻塞项见 [docs/V1_PROGRESS.md](docs/V1_PROGRESS.md)。**本文档以下内容描述的是旧版 `snowboard.py` / `src/snowboard_studio/` 实现**（仍可运行，旧 96 条测试仍通过），作为参考保留；新功能以 DESIGN.md v1.0 为准。

---

## 1. 一句话现状

M0（环境检查 + 归档 + 仓库）、M1（数据层 + 选片 + 剪辑清单）、M2（HUD + ffmpeg 渲染 + CLI + 合成素材 demo）**全部完成并推送**；96 条单元测试全过，合成素材端到端成片已验证。**唯一未做的两件事：真实 Osmo 360 素材实测、Windows 实机跑一遍。**

---

## 2. 仓库地图

```
snowboard.py                 零安装入口（自动把 src/ 加入 sys.path 后调 cli.main）
pyproject.toml               setuptools，零第三方依赖，requires-python>=3.10，console script: snowboard-studio
DESIGN.md                    系统设计（注意：原仓库没有 DESIGN.md，此文件是本会话按确认过的架构重建的）
README.md                    快速开始 / 子命令 / 能力边界
HANDOFF.md                   本文件
src/snowboard_studio/
  models.py                  异常类型、parse_iso/iso、SourceRef、SegmentSpan、require_mapping/optional_float
  timeline.py                ★ 全项目唯一时间轴公式 + DJI 文件名解析 + ffprobe/ffmpeg 容器时长探测
  heygo_archive.py           读归档：load_day / load_run_detail / chronological_runs / run_index_map /
                             find_run / run_at_index / find_nearest_run / segment_spans / build_index
  selector.py                确定性选片：highlights / diagnosis 两种模式，Candidate、SelectionCriteria、select()
  manifest.py                剪辑清单 v1：build_manifest / validate_manifest / load_manifest / write_manifest
  hud.py                     生成 ASS 字幕（HUD 只读真实字段，缺失跳过）
  ffmpeg_cmd.py              纯函数拼 ffmpeg 命令：cut_command / concat_command / concat_list_content / probe_duration
  render.py                  执行渲染：resolve_source + render_manifest（裁剪 → 烧 HUD → concat，失败回退重编码）
  envcheck.py                硬件/工具/归档检查（跨平台，Windows 用 PowerShell 查 GPU/显存）
  demo.py                    合成 CAM_* 测试视频 + 跑通 plan → render
  cli.py                     9 个子命令：env-check / days / day / archive-index / timestamp / plan / validate / render / demo
data/heygo/
  index.json                 归档索引（build_index 生成）
  days/<date>.json           10 个雪日 · 132 趟（2026-11-29 ~ 2026-12-15）
  days/2026-12-15/runs/*.json 6 趟完整 get_run 明细
scripts/check_env.py         不安装也能跑的环境检查
tests/                       unittest ×96（92 纯 Python + 4 真实 ffmpeg e2e；无 ffmpeg 自动跳过）
docs/                        M0_REPORT / WINDOWS_GUIDE / TEST_REPORT
```

---

## 3. Windows 上接手：5 步

```powershell
git clone https://github.com/whq731/Snowboard-AI-Studio.git
cd Snowboard-AI-Studio

# 1) 环境检查（把输出贴回 docs/M0_REPORT.md §2.2 即可补齐"当前 Windows"信息）
python snowboard.py env-check
python -m unittest discover -s tests -p "test_*.py"     # 期望 Ran 96 tests ... OK

# 2) 不需要任何真实素材，先跑通端到端
python snowboard.py demo                                # 成片在 out\demo\，约 12 秒

# 3) 真实素材：看开拍时间 / 容器时长
python snowboard.py timestamp --source "D:\...\CAM_20261215121850_0001_D.panorama.4K.mp4"

# 4) 有人工锚点时反推相机时钟偏移（video 内秒数 ↔ Heygo 时间戳）
python snowboard.py timestamp --source "D:\...\CAM_...mp4" --anchor-video-s 32 --anchor-heygo-time 2026-12-15T12:18:57+08:00

# 5) 选片 → 渲染
python snowboard.py plan 2026-12-15 --run-index 7 --source "D:\...\CAM_...mp4" --max-clips 3 --clock-offset 0 --out out\m.json
python snowboard.py render out\m.json --out out\2026-12-15_r07.mp4 --source-root "D:\footage"
```

要求：Python ≥ 3.10、ffmpeg 带 libx264 与 subtitles(libass)（`winget install Gyan.FFmpeg` 即可）。`ffprobe` / ExifTool / DJI Studio 都是可选项，缺失会自动降级。

---

## 4. 核心不变量（改代码前必须读）

1. **时间轴公式只在 `timeline.py` 定义一次**：
   `video_seconds = (heygo_time − recording_start).total_seconds() + clock_offset_s`
   `clock_offset_s = 相机时钟 − Heygo 时钟`；`recording_start` 来自文件名 `CAM_YYYYMMDDHHMMSS_...`，按 `tz_hours=8.0` 附 +08:00。
   校准只走 `compute_clock_offset(recording_start, video_seconds, heygo_time)`。**不要在别处另写一套。**
2. **分段结束时间不来自 Heygo**（接口不返回）：`seg[i].end = seg[i+1].start`，末段 = `run.start + duration_s`（见 `segment_spans`）。
3. **剪辑清单（manifest v1）是数据层与渲染层的唯一契约**。字段见 `manifest.py`；clip 用 `clip_start_s / clip_end_s / clock_offset_s / recording_start / source(文件名)` 表达定位，**不回灌 MP4 元数据**。
4. **禁止虚构**：Heygo 实测只有 `get_day` / `get_run` 两个工具，最细粒度是分段（segment）。单弯只有 `turn_count` 聚合数，没有单弯时间戳、没有时序数组、`score_version` 恒为 `unknown`。因此 L2（单弯剪辑）/ L3（实时立刃/速度曲线）/ L4 实时遥测**数据源不存在**，碰到需求直接说"做不了"，不要造字段。HUD 只展示清单里真实存在的值，缺就跳过。
5. **原始数据与素材只读**：归档 JSON 原样保存（只加 `archive` 溯源字段）；视频只读不写，不改原文件时间属性。
6. **选片分数由模式决定**（踩过的坑，见 §6）：highlights 用 `iq + 0.05*edge + 0.02*speed`；diagnosis 用 `1000*affected_ratio + affected_turns`。

---

## 5. 数据能力边界（实测结论，别推翻）

| 项 | 结论 |
|---|---|
| Heygo MCP 工具 | 只有 `get_day`（单页 50 趟 + cursor）、`get_run`（run_id） |
| 最细粒度 | segment（分段）；`turn_count` 只是分段内聚合弯数 |
| 时间戳 | 秒级 ISO8601 +08:00；分段只有 `start_time`，无结束时间 |
| 时序数据 | 无（只有标量峰值：`max_edge_angle_deg` / `max_speed_kmh` 等） |
| 可读历史 | 最近 10 个雪日，最早 2026-11-29（已全部归档） |
| notes 中的 `requires_pro` | 需 Pro，当前不可读 |
| 成片能力封顶 | **L1 分段级** |

归档覆盖面：`data/heygo/days/*.json` 10 天 132 趟；仅 2026-12-15 的 6 趟有完整分段明细（第 7/10/12/15/16/17 趟），其余趟在 `plan` 时自动回退为**整趟**剪辑并带 warning。想加明细：用 Heygo MCP 取 `get_run` 原始 JSON 存到 `data/heygo/days/<date>/runs/<run_id>.json`，再跑 `python snowboard.py archive-index`。

---

## 6. 踩过的坑（重犯成本高）

| 坑 | 表现 | 处理 |
|---|---|---|
| highlights 被 diagnosis 分数污染 | IQ 110 的段排到 IQ 117 前面 | 分数由 `mode` 决定，有回归测试 `test_highlights_unaffected_by_diagnosis_presence` |
| `--archive-root` 只认子命令后 | `test_cli` 全挂 invalid choice | 顶层与子命令都声明，子命令 `default=SUPPRESS` |
| Windows 反斜杠路径 | macOS 上 `Path(name).name` 切不开 `C:\x\CAM_...` | `parse_camera_filename` 用正则按 `\` 与 `/` 切 |
| ffconcat 单引号路径 | 目录名带 `'` 会断行 | `'\''` 转义，已用真实 ffmpeg 实测（`it's here` 目录） |
| macOS `/var` → `/private/var` | 路径断言不等 | 测试统一 `resolve()` 后比较 |
| `TestCase.run` 被覆盖 | unittest 异常 | 测试里属性改名 `heygo_run` / `detail`，别叫 `self.run` |
| Windows 控制台编码 | 中文可能 GBK 报错 | 代码统一 UTF-8 写文件；`env-check` 打印注意控制台编码（必要时 `chcp 65001`） |
| HUD 与 DJI 水印重叠 | 左上角叠加 | 已知局限，后续可加位置参数，当前不动 |
| concat 流复制失败 | 参数不一致的片段 | 自动回退重编码并写 warning（仅代码路径，未真实验证失败分支） |

---

## 7. 阻塞项与待办（按优先级）

**P0 · 只有你能做（需要真实素材）**
1. 放 1 个真实 Osmo 360 导出 MP4（或 `.OSV` 转出来的 MP4）到 Windows，跑 `timestamp` 确认：文件名 `CAM_YYYYMMDDHHMMSS_...` 解析出的开拍时间是否可信、容器时长对不对。
2. 用一个人工锚点（起滑/急停/摔倒画面）跑 `--anchor-video-s` + `--anchor-heygo-time` 反推出真实 `clock_offset_s`，记录到 `docs/M0_REPORT.md` 的待填表（如果偏差接近 0 也记一笔）。
3. 用真实素材跑一遍 `plan` → `render`，看 4K 全景的耗时、HUD 字号/位置、音轨对齐。把结果贴回 `docs/TEST_REPORT.md §3`。

**P1 · 代码侧可做（不依赖真实素材）**
- HUD 位置/字号参数化（`hud.py` 的 `_STYLE_TEMPLATE` + `render_manifest` 加 `hud_position` 即可，注意保持默认值不变）。
- 全景 4K 性能：`render` 目前走 `libx264` 软编。Windows 有 NVIDIA 时可加 `h264_nvenc` 分支（`ffmpeg_cmd.cut_command` 已收 `video_codec` 参数，直接透传即可）——这也是 osvcut 的原生路线，但**等真实素材测过再决定**是否引入。
- 多趟/多天批量编排（当前一次 `plan` 只处理一趟）。

**P2 · 明确不做（除非数据源变化）**
- 单弯级剪辑、实时立刃/速度曲线、3D 轨迹、任何形式的 AI 打分——Heygo 不提供，禁止编造。
- 回灌 MP4 CreationDate / timecode（osvcut 与 dji-osv2mp4 的路子）——我们已决定用剪辑清单代替，不改原文件。

---

## 8. 相关背景（选型结论，避免重复调研）

- `exodustw/dji-osv2mp4`：`.OSV → MP4` 并写 `Keys:CreationDate` + XMP description（`inject.py` 的 README 示例 `inject.py "*.mp4" 9` 应为 `-c 9`）。**可作素材准备工具**，不进我们的主链路。
- `ezshrimps/osvcut`：Windows + NVIDIA CUDA 的 AI 剪辑原型，源码实测**不写 CreationDate**、只写球面 XMP；第二阶段自动剪辑可参考，主链路暂不引入。
- `znbang/osv2gpx`：面向 DJI Avata 360 无人机，解析飞控 telemetry protobuf；Osmo 360 机身无 GPS，配 GPS 蓝牙遥控器才有 GPS。**待用真实 OSV 验证是否有 GPS**，有效再做轨迹回放（L3 以外唯一可能的增量）。
- Remotion：不用。HUD 用 ASS 字幕（ffmpeg libass `subtitles=`）足够且零 Node 依赖。
- 环境基线：macOS 侧 python3 3.13.12、ffmpeg N-92718（`~/bin/ffmpeg`，含 libx264/libass）；**无 ffprobe / ExifTool / DJI Studio / 真实素材**。

---

## 9. 交接自检清单

```powershell
python snowboard.py env-check                              # 应看到 FFmpeg [OK] libx264=True subtitles(libass)=True
python -m unittest discover -s tests -p "test_*.py"        # Ran 96 tests ... OK
python snowboard.py demo                                   # 产出 out\demo\demo_highlights_2026-12-15_r07.mp4（约 107s）
ffmpeg -ss 5 -i out\demo\demo_highlights_2026-12-15_r07.mp4 -frames:v 1 out\frame.png  # 抽帧看 HUD
```

四项都过 = 环境 OK。如果 `env-check` 报 ffmpeg 缺 subtitles 滤镜，换 `Gyan.FFmpeg` 的 full 构建；报字体缺失就 `--font "微软雅黑"`。

---

## 10. 让下一个会话的 AI 30 秒上手

> 你在做 Snowboard-AI-Studio（仓库根目录）。先读 `HANDOFF.md` 和 `DESIGN.md`，再按需读 `src/snowboard_studio/` 对应模块。
> 硬约束：Heygo 只有分段级数据（无单弯/时序，禁虚构）；时间轴公式只在 `timeline.py`；剪辑清单是唯一契约；原始数据与素材只读；零第三方依赖。
> 改完跑 `python -m unittest discover -s tests -p "test_*.py"`，保持 96 条全过；新增行为要补测试。
> 当前待办：等 Windows 真实素材做 P0 实测，其余见 `HANDOFF.md §7`。
