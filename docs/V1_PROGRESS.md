# v1.0（DESIGN.md 基线）进展报告：M0 → M1 → M2

> 日期：2026-12-17｜机器：Windows 11 本地工作站｜仓库：`F:\Snowboard-AI-Studio`
> 基线：[DESIGN.md](../DESIGN.md) v1.0（开发交接稿）。旧版 `snowboard.py` / `src/snowboard_studio/` 与旧文档保留可运行，作为参考实现。

---

## 1. M0 环境清单（实测）

| 项 | 实测值 |
|---|---|
| 系统 / 工作目录 | Windows 11 `Windows-11-10.0.26300-SP0 (AMD64)` ／ `F:\Snowboard-AI-Studio` |
| CPU / 内存 | Intel64 Family 6 Model 158 Stepping 10，6 逻辑核 ／ 31.9 GB |
| GPU | NVIDIA GeForce RTX 4060 Ti，8188 MiB 显存，驱动 621.01（`nvidia-smi` 可用） |
| 磁盘 | F: 总计 431.5 GB ／ 可用约 140 GB（生成 demo 素材与成片后略降） |
| Python | 3.13.14（`C:\Users\Administrator\.workbuddy\binaries\python\versions\3.13.12\python.exe`） |
| FFmpeg / ffprobe | 9.1-full_build（winget `Gyan.FFmpeg`），`libx264` ✓、`subtitles(libass)` ✓、`h264_nvenc` 在编码器列表中（仅列出，未做 NVENC 实测） |
| ExifTool | 13.68（winget `OliverBetz.ExifTool`，`%LOCALAPPDATA%\Programs\ExifTool\ExifTool.exe`） |
| Git / Node.js | Git 2.55.0 ／ Node v22.23.4 |
| 缺失（可选） | DJI Studio（未安装，仅导出原始 `.OSV` 时需要） |

---

## 2. M0 数据核验

### 2.1 归档

- 旧版布局 `data/heygo/days/...` 已**原字节拷贝**到新版布局 `data/raw/heygo/YYYY-MM-DD/day.json` 与 `runs/<run_id>.json`（`snowboard.ingest.migrate_legacy_archive`），旧目录未动。
- 入库（SQLite `data/catalog.sqlite`）：**10 个雪日 / 132 趟 / 6 趟明细 / 21 个分段**，与 `data/heygo/index.json` 一致。
- 原始 JSON 不改字段；`score_version` 恒为 `unknown`，`requires_pro` 字段原样保留在 raw 中。

### 2.2 样例（2026-12-15 第 7 趟，run_id `073ed983-…`）与 DESIGN §3.3 逐项核对

| 项 | DESIGN §3.3 | 归档实测 | 结果 |
|---|---|---|---|
| 开始 / 时长 | 12:18:50+08:00 / 157.36s | 同 | ✓ |
| 整趟 IQ / 弯数 / 距离 / 落差 | 117 / 45 / 987.68m / 152.52m | 同 | ✓ |
| 整趟最大立刃 / 最高速度 | 51.1° / 36.1km/h | 同 | ✓ |
| 四段 IQ | 92 / 110 / 117 / 109 | 同 | ✓ |
| 四段峰值刃角 | 26.5 / 37.3 / 41.4 / 51.1° | 同 | ✓ |
| 四段峰值速度 | 24.7 / 26.0 / 36.1 / 36.1 | 同 | ✓ |
| 四段弯数 | 14 / 8 / 11 / 12 | 同 | ✓ |
| 四段四维 | 见 §3.3 表 | 全部一致 | ✓ |
| 分段推算时长 | 0–50 / 50–85 / 85–119 / 119–157.36s | 由 `next_segment_start` + `run_end_inferred` 推出同值 | ✓ |
| 第 1 段诊断 | 弯形不对称 10/14 | `issue_closure_asymmetry` 10/14 | ✓ |
| 第 2 段诊断 | 甩板尾 3/8（前刃更多） | `issue_kicking_back_foot` 3/8，`edge_bias=toe_more` | ✓ |
| 四段 technique | 均为 skidding | 同 | ✓ |
| 分段落差之和 | 273.36m ≠ 整趟 152.52m | 52.04+52.04+84.64+84.64=273.36 | ✓（不累加） |
| 整趟 tempo | 0（不解释为没转弯） | `tempo.value=0`；45/157.36×60≈17.16 为**派生值** | ✓ |
| `score_version` | unknown | 同 | ✓ |

### 2.3 阻塞项（M0）

| # | 阻塞项 | 现状 | 解除条件 |
|---|---|---|---|
| B1 | **无真实 Osmo 360 素材**（`.OSV` / DJI Studio 导出 MP4 / `.LRF`） | 已搜索工作区、D:、F:（深度 6）——只有 demo 合成视频与无关电影文件 | 用户提供 2026-12-15 任意一份 OSV 或导出 MP4（放 `media/original/` 或告知路径） |
| B2 | 真实 OSV 元数据 / 第一帧绝对时间 / 时区 / 与 DJI Studio 导出映射未验证 | 无素材 + 未装 DJI Studio | 同 B1；导出一次样片后跑 `ingest` + `sync` |
| B3 | 真实相机时钟偏移未知 | 样例默认 `delta=0` 试算并给出 `uncalibrated` 警告，不静默 | 真实素材 + 人工锚点（`sync --anchor VIDEO_S@ISO --save`） |
| B4 | 本机 WorkBuddy 会话无 Heygo MCP 连接器（仅 agent-mail / nvapp） | 未接入实时拉取，`archive` 明确提示走离线 JSON；已有 10 天归档够 M1/M2 使用 | 后续接授权 MCP 客户端或继续手工导入 JSON |

---

## 3. M1 交付：SQLite 目录 + 素材索引 + 时间同步 + EDL v1

新增包 `snowboard/`（`python -m snowboard`）：

| 模块 | 职责 |
|---|---|
| `db.py` | SQLite schema v1：`snow_day / run / segment / asset / asset_mapping / calibration / candidate / project / job`，外键开启、迁移版本化 |
| `ingest.py` | 新版 raw 归档读取与入库（幂等），分段结束时间推算（`next_segment_start` / `run_end_inferred` / `provided`） |
| `assets.py` | 素材扫描与探测：ExifTool + ffprobe + 文件名（CAM_…）；**不把 mtime 当拍摄时间**；无时区/无时间标记 `assumed` / `unknown` 并告警 |
| `sync.py` | `delta_ms = H − 相机记录时刻`，`C = camera_start + delta`，`s = H − C`；单/多锚点最小二乘拟合线性漂移（斜率 > 0.5% 判为锚点矛盾，退回常数偏移）、残差与置信度；多文件覆盖求交、缺口、重复素材冲突 |
| `edl.py` | 同日同 `score_version` 分段百分位归一化评分（0.30 IQ + 0.25 流畅 + 0.20 立刃 + 0.15 时机 + 0.10 一致性；缺失按可用权重归一）；竖屏 EDL v1 生成/校验/保存 |
| `cli.py` | `archive / ingest / sync / select / preview / render / recap / demo` |

配置：`configs/presets.json`（时区 +08:00 来源标记、`tiktok_15s/30s/60s` 竖屏 1080×1920@30、权重、渲染默认）。

### M1 验收对照（DESIGN §12）

| 验收点 | 结果 | 证据 |
|---|---|---|
| 样例四段边界正确 | ✅ | `data/raw` 入库后：seg idx2 → 105–139s，idx3 → 139–177.36s（相机 12:18:30、delta=0） |
| 偏差正负 | ✅ | `delta=+2s` → 105→103、139→137；`delta=−2s` → 107–141 |
| 跨日 / 跨午夜 | ✅ | 23:55 开拍、次日 00:00:30 事件 → 330s |
| 缺片 / 部分覆盖 | ✅ | 120s 素材 → partial + 缺口 (15s 起 19s)；无交集 → none + 告警 |
| 多片覆盖 | ✅ | 120s + 60s 相邻素材 → 105–120 + 0–19 两段，标 `2 个素材` |
| 重复素材不静默 | ✅ | 两个同起始素材 → `conflict`，列出冲突对；`select` 对全 conflict 直接报错 |
| 无时区 / 无拍摄时间不猜测 | ✅ | 无时区 run 时间拒绝入库；无文件名无元数据 → `start_source=unknown`，不进映射窗口 |
| 未知版本/口径提示 | ✅ | EDL 带 `score_version=unknown` 警告与 `normalization_scope=day_percentile`（21 段候选池） |
| `recap` | ⏸ M3 占位（返回明确提示，退出码 2） | — |

---

## 4. M2 交付：1080×1920 竖屏基线成片（合成素材验证，**非真实滑雪成片**）

`python -m snowboard demo` 全流程：生成明确标记的合成竖屏素材 `CAM_20261215121830_0001_D.test.mp4`（1080×1920@30，180s，文件名时间 12:18:30 对齐设计样例）→ 入库 → 按 delta=0 试算（带 `uncalibrated` 警告）→ EDL → 渲染 → ffprobe 校验。

| clip | 段（1 起） | 源区间 | 画布时间 | 候选分 | IQ | 立刃 | 速度 | 弯数 / 节奏 |
|---|---|---|---:|---:|---:|---:|---:|---|
| `2026-12-15-r07-s03` | 第 4 段 | 139–149s | 0s | 0.8075 | 109 | 51.1° | 36.1 km/h | 12 弯 / 18.5 弯每分 |
| `2026-12-15-r07-s02` | 第 3 段 | 105–115s | 10s | 0.6825 | 117 | 41.4° | 36.1 km/h | 11 弯 / 19.3 弯每分 |
| `2026-12-15-r07-s01` | 第 2 段 | 70–80s | 20s | 0.5575 | 110 | 37.3° | 26.0 km/h | 8 弯 / 29.1 弯每分 |

- 成片：`out/demo_v1/output/2026-12-15/demo-2026-12-15-r07-tiktok_30s.mp4`（26 MB）
- ffprobe 校验：`1080x1920 @ 30fps`，h264 + aac，期望 30.0s / 实测 **30.021s**，`verified=True`
- HUD（`snowboard/hud.py`，ASS/libass）：冰蓝深海军蓝卡片风；顶部 `日期 · 第7趟 · 第3段`、大号 `IQ 117`、`本段最大立刃 / 本段最高速度 / 本段弯数·节奏 / 四维 / 整趟峰值`、底部亮点或诊断字幕、脚注「数据来自 Heygo 原分段统计（非剪辑片段实测）」、右上角水印「合成测试素材 · 非真实滑雪画面」
- 数值与归档一致（如第 3 段 IQ 117、41.4°、36.1 km/h、11 弯、四维 118.1/101.9/116.2/98.8）；缺失字段隐藏不补值
- 抽帧目检：`out/demo_v1/frame_4.png`、`frame_14.png`、`frame_24.png`（中文/数字/布局正常）
- 产物：`out/demo_v1/projects/demo-2026-12-15-r07-tiktok_30s/edl.json`、`out/demo_v1/catalog.sqlite`

---

## 5. 测试

```powershell
python -m unittest discover -s tests -p "test_*.py"
# Ran 150 tests in 11.3s — OK
```

- 新增 54 条：`test_v1_sync.py`(17) / `test_v1_edl.py`(13) / `test_v1_assets.py`(9) / `test_v1_ingest.py`(7) / `test_v1_render.py`(8，含 3 条真实 ffmpeg 竖屏渲染 e2e)
- 旧 `snowboard_studio` 96 条仍全过（含 4 条 ffmpeg e2e）

---

## 6. 已知限制与下一步

1. **P0（需要你）**：提供一份 2026-12-15 真实 Osmo 360 素材（OSV 或已导出 MP4，放 `media/original/` 或告知路径）。真实素材流程：
   ```powershell
   python -m snowboard ingest --heygo-json data/raw/heygo --media media/original
   python -m snowboard sync --date 2026-12-15 --anchor "<视频秒>@<Heygo ISO 时间>" --save
   python -m snowboard select --date 2026-12-15 --preset tiktok_30s --run-index 7
   python -m snowboard preview --project 2026-12-15-r07-tiktok_30s --commands
   python -m snowboard render --project 2026-12-15-r07-tiktok_30s --offline
   ```
2. M2 基线尚未做：1–2s 开场、片尾雪日总结卡、可选慢放、技术复盘/成长版 preset、HUD 安全边距参数化（已留 `configs/presets.json` 的 `hud` 配置，渲染尚未接入）。
3. 非竖屏素材当前按 `scale=increase + 居中裁切` 铺满 9:16；全景取景（yaw/pitch/fov）仅作为 EDL 字段保留，未接 v360 渲染。
4. `asset_mapping`（OSV→MP4 派生映射）、`candidate`（持久化候选）表已建，M1 仅在 `sync`/EDL 内联使用，未做独立 CRUD/人工确认流。
5. `h264_nvenc` 仅确认编码器存在，未做真实加速测试；默认仍 libx264。
6. 旧 `DESIGN.md`（重建版）已被 v1.0 替换；旧 `HANDOFF.md` / `docs/M0_REPORT.md` / `docs/TEST_REPORT.md` 描述的是旧 `snowboard.py` 实现，保留备查。
