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
# Ran 162 tests in 14.8s — OK
```

- v1 M1/M2 新增 54 条：`test_v1_sync.py`(17) / `test_v1_edl.py`(13) / `test_v1_assets.py`(9) / `test_v1_ingest.py`(7) / `test_v1_render.py`(8，含 3 条真实 ffmpeg 竖屏渲染 e2e)
- M3 新增 12 条：`test_v1_m3.py`（复盘事实/报告/海报尺寸/换照片只改照片区、`review_90s`+慢放、`adjust` 重算时间轴、缓存键、片头片尾卡、慢放渲染 e2e）
- 旧 `snowboard_studio` 96 条仍全过（含 4 条 ffmpeg e2e）

---

## 6. M3 交付（2026-12-17 续做，无需真实素材的部分）

| 功能 | 命令 / 位置 | 验证结果 |
|---|---|---|
| 片头卡 + 片尾雪日数据卡 | `render --bookends [--opening-s 1.2 --ending-s 2.0]`，`hud.build_card_ass` | `demo --bookends` → `...tiktok_30s-cards.mp4`：期望 33.2s / 实测 33.221s、1080×1920@30、h264/aac、verified；抽帧 `out/demo_v1/card_open.png` / `card_end.png` 正常 |
| 慢放 / 变速 | `select --slowmo 0.5`（0.5–2.0），渲染 `setpts=PTS/r` + `atempo=r` | `review_90s` + 0.5 倍速 → 90.0s 期望 / 90.021s 实测，verified（`out/demo_v1/cli_review.mp4`） |
| 技术复盘 preset | `configs/presets.json` 新增 `review_90s`（target 90s、chronological、单段≤25s） | run 7 四段按时间顺序 25+25+25+15s 全选；e2e 通过 |
| 人工修剪 / 顺序 / 确认 | `adjust --project P --clip C --source-in/--source-out/--playback-rate/--move-to`、`confirm --project P [--clip C]` | 改 s03 139→144s 后总时长 85s 且时间轴重算通过校验 `validate_edl`；`review_status` 记录 `adjusted` / `confirmed`；非法区间被拒 |
| 渲染缓存 / 失败恢复 | `projects/<id>/render_state.json`（键=EDL+渲染参数哈希），重复 `render` 复用产物；失败写 `project.state=failed/error`，原输入不动 | 第二次 `render` 输出「复用已有产物（缓存命中）」；`--force` 可强制重渲染 |
| HUD 安全边距参数化 | `configs/presets.json → hud.safe_margin_top/x/bottom`，`hud.build_hud_ass` 参数 | 单测断言 `safe_margin_top=320/safe_margin_x=120` 生效；默认值保持原布局 |
| 候选持久化 | `select` 写入 `candidate` 表（segment_key/asset_id/in_ms/out_ms/purpose/score/evidence/status） | 随 select 重新生成覆盖该趟 |
| 雪日复盘：模板报告 + 海报 | `recap --date 2026-12-15 --offline [--photo <图片>]`，`snowboard/recap.py` | 产出 `recap_2026-12-15.md`（7 节：概览/每趟/亮点/诊断/训练重点/10 日趋势/口径限制）+ `.json` + `poster_2026-12-15.png`（1080×1920，236KB）；示例照片版 `out/demo_v1/recap_photo/2026-12-15/poster_2026-12-15.png` |
| 海报「只换照片」约束 | `recap.render_poster(photo=...)` 只重绘 `PHOTO_RECT` 内区域 | 单测：换照片前后照片区外逐像素完全相同，照片区内不同；海报 17 趟 / 15.42km / 最佳 IQ 117 / 最高速 44.6 / 最大立刃 53.9° / 633 弯 |

> 海报/报告里的训练重点来自模板（`ISSUE_FOCUS` + `DEFAULT_FOCUS`），报告明确区分「原始事实」与「模板建议」；score_version=unknown、分段落差不累加、tempo=0 等口径限制写在海报页脚与报告第 7 节。

---

## 7. 已知限制与下一步

1. **P0（需要你）**：提供一份 2026-12-15 真实 Osmo 360 素材（OSV 或已导出 MP4，放 `media/original/` 或告知路径）。真实素材流程：
   ```powershell
   python -m snowboard ingest --heygo-json data/raw/heygo --media media/original
   python -m snowboard sync --date 2026-12-15 --anchor "<视频秒>@<Heygo ISO 时间>" --save
   python -m snowboard select --date 2026-12-15 --preset tiktok_30s --run-index 7
   python -m snowboard preview --project 2026-12-15-r07-tiktok_30s --commands
   python -m snowboard render --project 2026-12-15-r07-tiktok_30s --offline --bookends
   python -m snowboard recap --date 2026-12-15 --offline
   ```
2. 仍未做：BGM/音效、雪日成长版（跨多日混剪）、Remotion 动画（当前 ASS 已覆盖片头/片尾/数据卡与 HUD）、AI 文案/视觉复筛（P1，需要真实素材与 API 预算）、全景 v360 取景（EDL 已留 `view` 字段）、`asset_mapping` 表仅建表未接 OSV→MP4 映射导入。
3. 非竖屏素材当前按 `scale=increase + 居中裁切` 铺满 9:16；原始 `.OSV` 仍需 DJI Studio 导出或后续接 osvcut/v360。
4. 海报需要 Pillow（本机 13.0.0）；缺 Pillow 时 `recap` 报明确错误。字体使用系统微软雅黑（`msyhbd.ttc/msyh.ttc`，Windows 自带），非 Windows 自动回退到 Noto CJK。
5. `h264_nvenc` 仅确认编码器存在，未做真实加速测试；默认仍 libx264。`recap` 的 `trend` 直接展示归档 IQ，不做跨日绝对比较（报告已注明 score_version=unknown）。
6. 旧 `DESIGN.md`（重建版）已被 v1.0 替换；旧 `HANDOFF.md` / `docs/M0_REPORT.md` / `docs/TEST_REPORT.md` 描述的是旧 `snowboard.py` 实现，保留备查。

---

## 8. 真实素材验证（2026-12-17 录制，G:\DCIM\CAM_001 → media/original）

今天录的 4 段素材（8 个文件，共 7.4GB）已从 `G:\DCIM\CAM_001` 复制到 `media/original/`（只读复制，G 盘未动），并用真实文件完成素材索引与元数据核验。

| 编号 | 文件名时间(+08:00) | 容器 creation_time(UTC) | 规格 | 时长 | LRF 代理 |
|---|---|---|---|---|---|
| 0073 | 11:27:26 | 03:27:27Z（= 11:27:27，+1s） | **MP4 平面** 3840×2160 HEVC 29.41fps | 16.171s | 1280×720 16.171s（差 0ms） |
| 0074 | 11:29:04 | 03:29:05Z（= 11:29:05，+1s） | **OSV 双鱼眼** 2×3000×3000 HEVC 50fps | 170.773s | 2048×1024 170.760s（差 13ms） |
| 0075 | 11:39:41 | 03:39:42Z（= 11:39:42，+1s） | **OSV 双鱼眼** 2×3000×3000 HEVC 50fps | 138.859s | 2048×1024 138.840s（差 19ms） |
| 0076 | 12:32:41 | 04:32:42Z（= 12:32:42，+1s） | **OSV 双鱼眼** 2×3000×3000 HEVC 50fps | 125.867s | 2048×1024 125.880s（差 13ms） |

实测结论：

- **拍摄时间来源**：Osmo 360 在 OSV / MP4 / LRF 容器里写入的 `creation_time` 是 **UTC（带 Z）**，比文件名本地时间晚 1 秒（命名取整秒差）；`snowboard ingest` 优先采用带时区的元数据时间（`start_source=metadata`），与文件名相差 1s 在 2s 容差内，不告警。
- **OSV 不能直接当成片源**：双鱼眼 2×3000×3000@50fps，需要 DJI Studio 拼接/取景导出成平面或竖屏 MP4。
- **LRF 也不是等距柱状**：并排双鱼眼 2048×1024 h264 25fps（带音频），只能当低清预览/校时代理；与 OSV 时长差 ≤19ms，时间轴一致。
- **0073 是相机直出的平面 MP4**（4K HEVC 16.17s，自拍画面），可直接进渲染链路。
- 真实素材抽帧：`out/real_lrf_0074_frame.png`、`out/real_mp4_0073_frame.png`。

代码适配：`sync.filter_proxy_assets()` —— LRF 与同源主素材（OSV/MP4）时间重叠时不再误报 `conflict`：成片默认剔除 LRF 用主素材；`select --proxy` 预览模式优先用 LRF（EDL 带预览告警）。测试增至 **163 条全过**。

仍未完成（需要你）：

1. **DJI Studio 未安装** → OSV 拼接/取景导出（0074–0076 → 平面/竖屏 MP4）还没法做；装好后我可以按这个流程接：`ingest --media <导出目录> → sync → select → render --bookends → recap`。
2. **2026-12-17 的 Heygo 数据未归档**（本会话没有 Heygo MCP 连接器，`data/raw/heygo` 最新只到 12-15）→ 今天的素材还不能按分段自动选片；从 Heygo 客户端导出 12-17 的 `get_day` / `get_run` JSON 后可用 `python -m snowboard archive --date 2026-12-17 --from-json <路径>` 导入。
3. **开源 OSV 直转已实测可用**（见 `docs/OSV_OPENSOURCE_EVAL.md`）：`osvcut` 可直接把 OSV 片段渲染成 9:16 竖屏 MP4；`dji-osv-converter` 可把 OSV 转成 4K/8K 10-bit 全景 MP4（本机 4K 30s 138.8s / 8K 3.4 fps；非 8K 录制需本地校准缩放补丁；仓库无 LICENSE 需先授权）。DJI Studio 已从强制依赖降为可选兜底（DESIGN.md §9 已更新）。下一步：新增 `snowboard/panorama.py` 适配 osvcut。

---

## 9. 2026-12-17 真实雪日闭环（Heygo 数据 + 真实 OSV，全程无 DJI Studio）

**输入**：资料库 zip `heygo_2026-12-17_raw.zip`（day.json + 15 趟 get_run 明细）→ `python -m snowboard archive --date 2026-12-17 --from-json …` → 入库 **15 趟 / 15 明细 / 39 段**；素材 `media/original/` 的 4 段真实录制（0073 平面 MP4、0074/0075/0076 OSV）。

**时间匹配（delta=0 未校准试算，LRF 代理已自动剔除）**：
- 0074（11:29:05–11:31:55）→ 第 2 趟 段1 尾部 82s + 段2 80s（IQ 97）
- 0075（11:39:42–11:42:00）→ 第 3 趟 段2 122s（IQ 104）
- 0076（12:32:42–12:34:47）→ 第 9 趟 段2 99s（IQ 115，当日最佳分段）
- 0073 平面 MP4 16s 落在第 2 趟段1 内（休息自拍）；其余 12 趟无对应素材（`none`）

**雪日集锦**（新增 `select --all-runs` 跨趟选片 + `snowboard/panorama.py` 调 osvcut 直接渲染 OSV 片段）：

| 顺序 | 片段 | 来源 | 取景 | HUD |
|---|---|---|---|---|
| 1 | 2026-12-17-r09-s01 | 0076 OSV 22–32s | 1080×1920 yaw0/pitch0/fov90，flow 接缝 + IMU 水平校正 | IQ 115 / 41.3° / 40.8 km/h / 30 弯 / 18.2 弯每分 |
| 2 | 2026-12-17-r03-s01 | 0075 OSV 15–25s | 同上 | IQ 104 / 44.0° / 38.1 km/h / 26 弯 |
| 3 | 2026-12-17-r02-s01 | 0074 OSV 82–92s | 同上 | IQ 97 / 39.5° / 43.1 km/h |

- 成片：`output/2026-12-17/2026-12-17-day-tiktok_30s-cards.mp4`（含片头「雪日高光」+ 片尾「雪日数据卡」）：**33.221s / 1080×1920@30 / h264+aac / 44.6MB / verified=True**；渲染总耗时 2m33s（3 次 osvcut 1080×1920@30 片段 + HUD + 卡片 + 拼接）
- 抽帧：`out/osv_eval/real_0.6s.png`（片头）、`real_6s.png` / `real_16s.png` / `real_26s.png`（三段 HUD）、`real_31.8s.png`（片尾数据卡）
- 复盘：`output/2026-12-17/recap_2026-12-17.md`、`poster_2026-12-17.png`（1080×1920）、`recap_2026-12-17.json`；概览 15 趟 / 13.06 km / 最佳 IQ 115 / 最高速 47.9 / 最大立刃 52.8°，与用户提供的 Heygo 文档完全一致
- 测试：165 条全过（新增跨趟 EDL、日卡、panorama spec 3 条；归档计数更新为 11 天 147 趟 21 明细 60 段）

**已知限制**：本次未校准相机时差（delta=0 假设，`uncalibrated` 警告）；待用人工锚点（如起滑/摔倒瞬间）校准后可复跑。选片只覆盖 4 段素材对应的时间窗；其余时段标 `none` 并提示。

---

## 10. 自动取景：修复「成片里看不到人和滑行」（2026-12-17 晚）

**问题**：§9 的成片默认取景 `yaw=0, pitch=0, fov=90`（osvcut flat 模式朝相机前方/下坡方向），但实际相机装法下骑手在相机**后方**（等距柱状全景里约 lon −120°～−170°），成片只有雪道和远处路人。

**根因**：osvcut 的 `flat` 取景与 `equirect` 在同一相机系（M 只做水平校正），所以 `yaw = 等距柱状 lon`、`pitch = 等距柱状 lat`；默认 0/0 等于看向骑手背后。另外骑手相对相机的位置会随转弯/持杆摆动，10s 内漂移可达 50°，固定 yaw/pitch 也不够。

**方案（`tools/auto_frame.py` + `snowboard/panorama.py::auto_view`）**：
1. 每 0.5s 从 OSV 解一帧 1440×720 等距柱状全景（osvcut 的 `FrameReader`/`Lens.sample`/`level_frames`），水平滚动 180° 把接缝移到正前方；
2. YOLO11n（`models/yolo11n.pt`，5.4MB，缺失自动下载）检测 `person`，取**面积最大**且 ≥ 全景 1% 的框（骑手离相机最近，面积 ~6%；其他雪友 <0.5%），框心 → 等距柱状 lon/lat → 骑手方向；
3. 缺失样本线性插值、yaw 解卷绕、3 点滑动平均；
4. 按 `configs/presets.json → framing` 把骑手放到画面 `(target_x=0.72, target_y=0.53)`（偏右给左上 HUD 留位），用精确旋转求解每个关键帧的 `(yaw, pitch)`（`solve_view`），`fov=100`（竖屏水平 100°/垂直 ~129°）；
5. 结果写入 EDL `clip.view = {auto, fov, target_x, target_y, rider_coverage, keys:[{t,yaw,pitch,fov}...]}`（21 个关键帧/10s 片段），osvcut spec 用 `keys` 插值（`interp_kf`，yaw 走最短弧）；
6. 缓存 `data/cache/framing/<sha1>.json`；`select` 时自动执行（仅真实存在的 `.osv`），失败/未检出骑手时回退 `default_view` 并写 warning；
7. 人工覆盖：`select --view "yaw,pitch,fov"` 强制静态取景，`select --no-auto-frame` 关闭跟踪；
8. `adjust` 改了源区间且该段是自动跟踪取景时，按新区间重跑跟踪（失败保留旧 keys 并裁掉越界帧）。

**验证**（2026-12-17 雪日集锦，3 段各 10s：0076 22–32s / 0075 15–25s / 0074 82–92s）：
- 三段骑手检出率均 `1.0`（20/20 采样）；成片抽帧 `out/osv_eval/v3_2s/6s/9s/12s/16s/19s/22s/26s/29s.png`、拼图 `v3_sheet.png`：骑手全身（头到雪板）始终在画面右侧，HUD 在左侧基本无遮挡（仅四维行边缘轻触手臂）
- 成片：`output/2026-12-17/2026-12-17-day-tiktok_30s-cards.mp4` — 33.221s / 1080×1920@30 / h264+aac / 46.3MB / verified=True
- 测试：186 条全过（新增 `tests/test_v1_framing.py` 21 条：spec keys、view 校验、静态回退、自动取景接入、EDL 指纹变化、CLI `--view` 解析、adjust 重跟踪/失败保留 keys）

**更正**：§9 写的「渲染总耗时 2m33s」不准确；本次实测 osvcut flow 接缝在 RTX 4060 Ti 上 1080×1920@30 约 1.2 s/帧（fps=30 时步进 2 → 25fps 输出），10s 片段约 5 分钟，3 段 + 卡片 + 拼接合计 **14m42s**（`out/osv_eval/render_1217_v3.log`）。

**依赖提醒**：自动取景和 osvcut 都在仓库 `.venv` 下跑（torch cu128、opencv、numpy、`ultralytics`）；`.venv` 缺失时 `auto_view` 失败会回退静态取景并提示。`models/*.pt` 不入库（`.gitignore`）。

---

## 11. 取景居中 + 画面缩放 + 关键帧确认 + 立刃刻度条（2026-12-17 晚二轮）

**需求**：① 先取 Heygo 滑行最好的几段 → 匹配视频 → 对齐时间与数据；② 尽量实时展示立刃等数据；③ OSV 人物居中、画面缩放（不要全是人）；④ 先出关键帧确认，不剪完整视频。

**选片（Heygo 全网最好 vs 有素材覆盖）**：
- 2026-12-17 15 趟 39 段里评分最高的几段**当时都没在录**：r15s2 0.926(IQ108) / r05s2 0.922(IQ109) / r14s2 0.868(IQ110) / r06s2 0.862(IQ107) / r11s2 0.861(IQ111) / r07s3 0.841(IQ110)
- 有素材覆盖的分段（`sync` 映射，LRF 代理已过滤）：r09s2 0.779 IQ115 覆盖99s ｜ r03s2 0.775 IQ104 覆盖122s ｜ r02s2 0.476 IQ97 覆盖81s ｜ 部分覆盖 r02s1 0.300 IQ77 / r03s1 0.183 IQ83 / r09s1 0.099 IQ76
- 结论：当前入选的 3 段（r9s2 / r3s2 / r2s2）就是**有视频覆盖里最好的 3 段**，无需换段；未校准（delta=0，uncalibrated）

**实时数据说明（不可伪造）**：Heygo 原始 JSON 只有分段聚合（iq/max_edge_angle_deg/max_speed_kmh/turn_count/tempo/avg_radius_m/iq_dimensions/diagnosis/technique/turn_shape），**没有逐弯时间戳、连续刃角或速度曲线**。按 DESIGN §8.2 不提供伪实时曲线；改为在 HUD 里给「本段最大立刃 / 本段最高速度」加**刻度条**（0–90°、0–60 km/h，按分段峰值填充），并保留「数据来自 Heygo 原分段统计（非剪辑片段实测）」脚注。真正逐秒立刃需要 P2 实测遥测或经标注验证的视觉估算，当前数据源做不到。

**取景调整**：`configs/presets.json → framing`：`target_x 0.72 → 0.55`（接近居中、略偏右）、`target_y 0.53`、`fov 100 → 125`（竖屏垂直约 147°，画面明显缩放、保留雪道/山景）；骑手仍由 YOLO 自动跟踪（检出率 1.0）。`edl.py` / `panorama.auto_view` / `tools/auto_frame.py` 的默认值同步更新。

**HUD 紧凑版（`snowboard/hud.py`）**：
- 字号：Kicker 42→36、Badge 148→118、Metric 48→44、Dims 36→30、Peak 40→34；四维拆两行，HUD 宽度显著收窄，不压住居中人物
- 新增 `HUDGauge` / `HUDScale`：立刃、速度各一根横向刻度条（背景 + 冰蓝填充 + 右侧刻度文字），宽度随画布宽度缩放（1080 → 360px）
- 整趟峰值与分段峰值相同（±0.05）时不再重复显示该行，进一步让出画面
- 片头/片尾数据卡用内联 `\fs` 保持原字号

**关键帧确认命令（不渲染整片）**：`python -m snowboard frames --project 2026-12-17-day-tiktok_30s [--times 1.5,5,8.5] [--fractions 0.2,0.5,0.8]`
- `snowboard/frames.py`：OSV 素材每帧调 osvcut 渲染 0.06s（取首帧，带 view keys 插值 `view_at`，与 osvcut `interp_kf` 同规则）；MP4 素材 ffmpeg 抽帧；HUD 用 `setpts=PTS+τ/TB → subtitles → setpts=PTS-τ/TB` 叠到片段内时间 τ；PIL 拼对照图 + `frames.json`
- 本次卡片：9 张（3 段 × 2/5/8s），输出 `output/2026-12-17/frames/2026-12-17-day-tiktok_30s/`：`2026-12-17-r09-s01_f{2.0,5.0,8.0}s.png`、`r03-s01_*`、`r02-s01_*`、`sheet.png`、`frames.json`；耗时 1m22s

**测试**：195 条全过（新增 `tests/test_v1_frames.py` 9 条：view_at 缓动/最短弧、刻度条像素宽度与刻度文字、整趟峰值去重、generate_frames 真实 ffmpeg 抽帧/慢放源时间映射/越界拒绝）。

---

## 12. 只剪 IQ115 + IQ104 两段成片（2026-12-17 晚三轮）

**选片**：新增 preset `tiktok_30s_top2`（target 30s / max_clip 15s / max_clips 2，按 score 取前 2 段）→ EDL 项目 `2026-12-17-top2-tiktok_30s`：
- 片段 1：`r9s2`（IQ 115，41.3° / 40.8 km/h / 30 弯 / 18.2 弯每分）源 0076 22–37s（15s，自动跟踪 31 关键帧，检出 1.0）
- 片段 2：`r3s2`（IQ 104，44.0° / 38.1 km/h / 26 弯 / 12.8 弯每分）源 0075 15–30s（15s，自动跟踪 31 关键帧，检出 1.0）
- 成片：`output/2026-12-17/2026-12-17-top2-tiktok_30s-cards.mp4`，**33.233s / 1080×1920@30 / h264+aac / 44.9MB**（1.2s 片头 + 15s + 15s + 2.0s 片尾）；渲染 13m20s；抽帧拼图 `output/2026-12-17/2026-12-17-top2-sheet.png`

**片头卡 bug 修复**：雪日集锦（`day_mode`）原来在片头显示 `edl.run` 的单趟 IQ（实际是第 1 趟 IQ 91），已改为「入选片段最佳 IQ」（显示 `2 段精选 · 30.0s · 最佳 IQ 115`），补单测；只重做片头卡 + 重拼接成片（没有整片重渲染）。

**数据是否会随滑行动态变化 / 能否匹配动作**：
- 当前**不会**动态变化。HUD 显示的是 Heygo 对该「分段」的整段聚合值（最大立刃/最高速度/弯数/节奏/四维/诊断），整个片段内恒定；有入场淡入动画但数值不随动作变。
- Heygo JSON 只有分段级字段（`max_edge_angle_deg`、`max_speed_kmh`、`turn_count`、`tempo`、`avg_radius_m`、`iq_dimensions`、`diagnosis`、`technique`、`turn_shape`），**没有逐弯时间戳，也没有连续刃角/速度序列**，所以无法把某个数值对齐到某一秒/某一个弯，也不做伪实时（DESIGN §8.2）。
- 想做到「随动作变化」的可行路线：① 真实遥测接口（P2，当前无）；② OSV 自带 IMU 求相机横滚/换刃节奏——粗测 r9s2 15s 内横滚过零 ~6 次（≈12 次/分）vs Heygo 节奏 18.2 弯/分、r3s2 粗测 32 次/分 vs Heygo 12.8 弯/分，**自拍杆 IMU 与换刃节奏没有稳定对应**，只能当待验证的估算项，且相机 IMU ≠ 雪板立刃角；③ 视觉估算单弯/立刃（P1/P2 研究，需标注样片验证）。
