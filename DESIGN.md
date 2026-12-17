# Snowboard AI Studio 系统设计（DESIGN.md）

> 版本：v1.0（2026-12-17）
> 说明：本文件是 M0 阶段**重建**的设计文档。原仓库在克隆时仅有 README 两行文字、不存在 DESIGN.md，
> 因此按本会话已确认的产品目标、Heygo MCP 实测结论与六模块解耦架构整理成文，作为后续开发的唯一依据。
> 任何实现与本文冲突时，以本文的「数据契约」与「能力边界」两节为准；如需变更，先改文档再改代码。

---

## 1. 产品目标

**一句话**：把 Heygo 的滑行数据（分段级）和 DJI Osmo 360 拍下的视频在时间轴上对齐，自动挑出值得看的片段，叠上真实数据 HUD，渲染成一条可直接分享的成片——全程本地、确定性、零大模型 Token。

**目标用户**：用 Heygo 记录滑雪、用 Osmo 360 拍摄的个人滑雪者（当前即项目作者本人）。

**核心价值**

1. **不靠手感找片段**：按 IQ / 立刃 / 速度 / 诊断出的问题自动定位到具体分段和秒数。
2. **数据不造假**：HUD 上每个数字都来自 Heygo 原始字段，不生成不存在的实时遥测曲线。
3. **可复现**：同一份归档数据 + 同一份视频 → 同一份剪辑清单 → 同一条成片，不需要联网调模型。
4. **保留原始素材**：不修改、不回灌任何原始 .OSV / MP4 元数据；所有中间决策落在剪辑清单（JSON）里。

**明确的非目标（本阶段不做）**

- 不做单弯级（L2）剪辑与点评：Heygo 接口不提供单弯时间戳与逐弯评分。
- 不做实时遥测（L3）曲线/3D 轨迹叠加：Heygo 不提供连续时序数据。
- 不做 360 全景拼接算法：原始 .OSV → 普通 MP4 由 DJI Studio（或后续 osvcut）负责，本项目只消费其输出。
- 不追求自动调色、转场、BGM 编排等「剪辑审美」功能：先保证数据与时间轴正确。

---

## 2. 数据源与能力边界

### 2.1 Heygo MCP（实测结论，2026-12-17）

| 项 | 实测结果 |
|---|---|
| 工具数量 | **2 个**：`mcp__heygo__get_day`（参数 `date` / `cursor`，单页 50 趟）、`mcp__heygo__get_run`（参数 `run_id`） |
| 最细粒度 | **分段（segment）**，附带 `turn_count` 聚合值；**没有单弯数组** |
| 时序数据 | **没有**。立刃、速度只有分段/整趟的峰值与均值（标量），无 ≥10Hz 采样序列 |
| 时间精度 | 整趟与分段起始时间为秒级 ISO8601（`+08:00`）；分段**结束时间不返回** |
| 评分 | 整趟与分段有 `iq`（整数）与 `iq_dimensions` 四维（timing/pressure/flow/consistency）；`score_version` 恒为 `unknown` |
| 诊断/亮点 | 分段可带 `diagnosis`（issue_id、title、affected_turns、total_turns、affected_ratio…）与 `highlight`（headline、why_good、next_run） |
| 历史范围 | 可读最近 10 个雪日（早期 `get_day.ski_days` 列表）；更早历史 `history_truncated` 或不可读 |
| 权限 | 部分 `notes` 带 `requires_pro`，Pro 能力未开通不保证返回 |

### 2.2 成片能力分级

| 级别 | 定义 | 本项数据是否支持 | 结论 |
|---|---|---|---|
| **L1** | 分段级：按 Heygo 分段选片、分段内整段呈现、分段指标 HUD | ✅ | **本项目实现范围** |
| L2 | 单弯级：定位到单个弯、逐弯点评/高亮 | ❌ 无单弯时间戳 | 不可做 |
| L3 | 实时遥测：立刃角/速度随时间曲线、换刃事件、轨迹回放 | ❌ 无时序数据 | 不可做（禁止用分段峰值伪造曲线） |
| L4 | 姿态/3D 重建（相机 IMU 推算立刃角等） | ⚠️ 理论可做但相机在自拍杆上，相机姿态 ≠ 雪板立刃角；立刃以 Heygo 为准 | 不纳入本阶段 |

### 2.3 Osmo 360 视频侧

- 原始 `.OSV` 由 DJI Studio 导出为普通 MP4（如 `CAM_YYYYMMDDHHMMSS_XXXX_D.panorama.4K.mp4`）；本项目渲染只消费导出后的 MP4。
- 拍摄开始时刻以 **DJI 文件名** 中的 14 位本地时间为主（无时区，按 `--tz-hours`，默认 +8 补齐），容器 `creation_time` 仅作交叉验证（`timestamp` 子命令展示，不参与主计算）。
- 相机时钟与手机（Heygo）时钟存在偏差，用人工锚点反推 `clock_offset_s`（见 §4.1）。

---

## 3. 系统架构

### 3.1 六模块概念架构与仓库实现映射

| 概念模块 | 职责 | 仓库实现 | 状态 |
|---|---|---|---|
| A 时间同步引擎 | 文件名/容器时间解析、时间轴公式、时钟校准、分段起止推算 | `timeline.py` + `heygo_archive.segment_spans` | ✅ M1 |
| B 精彩片段筛选 | 确定性选片规则（highlights / diagnosis） | `selector.py` | ✅ M1 |
| C 原始素材转 MP4 | .OSV → MP4（全景导出） | 外部：DJI Studio（可选后接 osvcut） | ⏸ 外部工具，M2 不依赖 |
| D AI 镜头复筛 | 用多模态模型复核画面 | 预留，不实现（降 Token 原则优先） | ⏸ 未来 |
| E 渲染与字幕 | 裁剪、HUD 烧录、拼接 | `hud.py` + `ffmpeg_cmd.py` + `render.py` | ✅ M2 |
| F 清单与数据层 | 本地归档读取、剪辑清单契约 | `heygo_archive.py` + `manifest.py` | ✅ M1 |

> 与最初讨论的差异：模块 E 原拟用 Remotion + FFmpeg，M2 改为 **ASS 字幕（libass `subtitles` 滤镜）** 烧录 HUD，去掉 Node/浏览器重依赖；ASS 仍是可替换实现，清单契约不变（后续可替换为 Remotion 渲染器而不改数据层）。

### 3.2 数据流

```
Heygo MCP (get_day/get_run)        原始 .OSV
        │ 人工触发归档（M0 已完成）      │ DJI Studio 导出
        ▼                              ▼
 data/heygo/days/*.json          CAM_*.mp4（本地素材，不入库）
 data/heygo/days/<date>/runs/*.json
        │                              │
        └──────────┬───────────────────┘
                   ▼
      A timeline + heygo_archive        ← 文件名解析 recording_start；segment_spans 推算分段结束
                   ▼
      B selector（highlights / diagnosis）
                   ▼
      F manifest.json（剪辑清单 v1）    ← 数据层与渲染层唯一契约
                   ▼
      E hud.py（ASS）→ ffmpeg_cmd（裁剪/拼接命令）→ render.py（执行）
                   ▼
               成片 out/*.mp4
```

### 3.3 代码结构

```
Snowboard-AI-Studio/
├─ DESIGN.md               本文档
├─ README.md               快速上手
├─ snowboard.py            零安装入口（python snowboard.py <cmd>）
├─ pyproject.toml          打包配置（console script: snowboard-studio）
├─ data/heygo/             Heygo 归档（10 天 132 趟 + 6 趟明细 + index.json）
├─ docs/
│   ├─ M0_REPORT.md        环境检查报告 / 技术选型 / 阻塞项
│   ├─ WINDOWS_GUIDE.md    Windows 本地开发与运行指南
│   └─ TEST_REPORT.md      测试与端到端 demo 结果
├─ scripts/check_env.py    环境检查脚本（等价 CLI env-check）
├─ src/snowboard_studio/
│   ├─ models.py           异常、parse_iso/iso、SourceRef、SegmentSpan
│   ├─ timeline.py         时间轴公式与解析/校准
│   ├─ heygo_archive.py    归档读取、segment_spans、索引
│   ├─ selector.py         候选构建 + 选片规则
│   ├─ manifest.py         清单生成/校验/读写
│   ├─ hud.py              ASS 生成
│   ├─ ffmpeg_cmd.py       ffmpeg 命令纯函数 + 探测
│   ├─ render.py           渲染执行（dry-run / 真实渲染）
│   ├─ envcheck.py         环境检查
│   ├─ demo.py             合成测试素材
│   └─ cli.py              子命令
└─ tests/                  unittest（96 条，纯标准库）
```

---

## 4. 数据契约

### 4.1 时间轴公式（全项目唯一定义：`timeline.py`）

```
video_seconds = (heygo_time - recording_start).total_seconds() + clock_offset_s
clock_offset_s = 相机时钟 − Heygo 时钟（秒）
反推：clock_offset_s = anchor_video_seconds − (anchor_heygo_time − recording_start)
```

- `recording_start`：DJI 文件名 `CAM_YYYYMMDDHHMMSS_XXXX_X.*` 的 14 位时间（naive）附 `+tz_hours`（默认 +8）。
- `clock_offset_s > 0` 表示相机时钟比 Heygo 快，同一事件在视频里**更晚**出现。
- 分段结束时间：`seg[i].end = seg[i+1].start`；最后一段 `end = run.start + run.duration_s`（`segment_spans`）。
- 越界处理：起点 `< 0` 夹到 0 并记 warning；已知素材时长时终点夹到时长；`end <= start` 抛 `TimelineError`。

### 4.2 归档格式（`data/heygo/`）

```
data/heygo/
├─ index.json                     # archive-index 生成：天数/趟数/明细数
└─ days/
   ├─ 2026-12-15.json             # get_day 原始返回 + archive:{source,fetched_at}
   ├─ …（共 10 天 132 趟）
   └─ 2026-12-15/runs/<run_id>.json  # get_run 原始返回（6 趟明细）
```

- **原样保存** Heygo 返回，不裁剪字段；唯一附加字段是 `archive` 溯源（`source`、`fetched_at`）。
- `chronological_runs()` 只排序不改写；趟序号（1 起）= 当天按 `start_time` 升序的位置。
- 只有归档了 `get_run` 明细的趟才能做分段级剪辑；否则回退整趟（`level="run"`，`segment_index=-1`）。

### 4.3 剪辑清单 Manifest v1

顶层：`manifest_version`(=1)、`project`、`date`、`generated_at`、`source{path, recording_start, clock_offset_s, duration_s}`、`selection{mode, min_iq, min_duration_s, max_clips, issue_id, sort}`、`clips[]`、`warnings[]`。

`clips[i]`：`clip_id`（`<date>-r<趟两位>-s<段两位>` 或 `-run`）、`run_id`、`run_index`、`segment_index`、`level`、`source`（视频文件名）、`recording_start`、`clip_start_s`、`clip_end_s`、`clock_offset_s`、`duration_s`、`start_time`、`end_time`、`telemetry`、`highlight`、`diagnosis`、`reason`。

- `validate_manifest()` 校验：版本、`date`、`source.path/recording_start`、`clips` 非空、每段必需字段、`0 <= clip_start_s < clip_end_s`、`telemetry` 为对象。
- 渲染层只读清单，不读 Heygo 原始结构；**不回灌**任何 MP4 元数据。

### 4.4 HUD（ASS）字段映射

| HUD 行 | 内容 | 数据来源 |
|---|---|---|
| 标题（HUD） | `日期 · 第N趟 · 第M段（分段为 segment_index+1）· IQ x` | `date`、`run_index`、`segment_index`、`telemetry.iq` |
| 指标（HUDSmall） | `立刃 x° · 速度 x km/h · n 弯 · 节奏 x/min` | `max_edge_angle_deg`、`max_speed_kmh`、`turn_count`、`tempo_turns_per_min`（为 0 时省略） |
| 四维（HUDSmall） | `时机/施压/流畅/一致` | `telemetry.iq_dimensions` |
| 副标题（HUDSub） | `诊断 · <title>` 或 highlight 的 `headline` | `diagnosis.title` / `highlight.headline` |

字段缺失自动跳过，绝不补默认值或估算值；ASS 生成于渲染临时目录，ffmpeg 滤镜只传文件名（规避 Windows 路径转义）。

---

## 5. 功能需求

| 编号 | 需求 | 实现 | 验收 |
|---|---|---|---|
| FR-1 | 归档与查询 Heygo 雪日/趟数据（离线只读） | `heygo_archive`：`days`/`day`/`archive-index` | 10 天 132 趟可列；明细 6 趟 |
| FR-2 | 解析视频拍摄时间与容器时长 | `timeline`、`timestamp` 子命令 | 文件名时间正确；缺工具优雅降级 |
| FR-3 | 用锚点校准相机时钟偏移 | `compute_clock_offset`、`plan --anchor-*`、`timestamp --anchor-*` | 反推值与手算一致 |
| FR-4 | 按模式选片（highlights / diagnosis） | `selector`、`plan` | 规则确定、可复现、可单测 |
| FR-5 | 生成/校验剪辑清单 | `manifest`、`validate` | 合法清单通过；非法清单返回 2 并列出错误 |
| FR-6 | 按清单裁剪 + HUD 烧录 + 拼接成片 | `hud`、`ffmpeg_cmd`、`render` | 有 ffmpeg 机器上产出可播放 MP4 |
| FR-7 | 无真实素材也能端到端验证 | `demo`（合成 `CAM_*` 测试视频） | `demo` 一条命令出片 |
| FR-8 | 环境检查（硬件/工具/归档） | `envcheck`、`scripts/check_env.py` | Windows 上可贴报告 |
| FR-9 | 段级回退：无明细的趟按整趟剪辑 | `candidates_for_run(detail=None)` | `level=run`，warning 说明 |

**选片规则（确定性）**

- `highlights`：候选需 `duration_s >= min_duration_s` 且 `iq >= min_iq`；分值 `score = iq + 0.05*max_edge_angle_deg + 0.02*max_speed_kmh`（立刃/速度为小幅 tie-bias）；默认按分值降序（同分按开始时间、段号），`--sort chronological` 可按时间顺序；截断 `max_clips`。
- `diagnosis`：只保留带 `diagnosis` 的分段（可用 `--issue-id` 过滤）；`score = 1000*affected_ratio + affected_turns`，降序。
- 分数**由模式决定**，不因候选恰有 diagnosis 而在 highlights 模式下获得大量纲分数（已有回归测试）。

---

## 6. 里程碑

| 阶段 | 内容 | 状态 |
|---|---|---|
| **M0** | 环境检查；工具链确认；Heygo 授权与能力实测；归档历史雪日；建仓库与基础环境；真实 OSV 时间映射验证；输出报告与阻塞项 | ✅ 基本完成（真实 OSV 验证因无素材阻塞，见 M0 报告） |
| **M1** | 数据层（归档读取）、时间轴引擎、选片规则、剪辑清单 | ✅ 完成（96 条单测覆盖） |
| **M2** | HUD（ASS）生成、ffmpeg 命令构建、渲染执行、合成素材端到端 demo | ✅ 完成（真实 ffmpeg 渲染测试通过） |
| M3（建议下一步） | Windows 实机跑 `envcheck`；真实 12-15 素材跑 `timestamp` / `plan --anchor-*` / `render`；评测是否需要 osvcut 自动切片与更高阶 HUD | ⏸ 待用户 Windows 侧运行 |
| M4（可选） | 多趟/多素材合并清单；DJI Studio 导出自动化；osv2gpx 验证 OSV 是否含 GPS | ⏸ 未开始 |

---

## 7. 验收标准

**M0 验收**

1. 输出 `docs/M0_REPORT.md`：环境检查结果（含 Windows 检查脚本）、技术选型结论、阻塞项清单。✅
2. Heygo 数据归档入库：至少覆盖当前可读全部 10 个雪日；明细至少 1 趟完整。✅（10 天 132 趟，6 趟明细）
3. 仓库可克隆、结构清晰、`.gitignore` 不收录素材视频。✅

**M1 验收**

1. `python -m snowboard_studio days / day 2026-12-15` 输出正确。✅
2. `plan 2026-12-15 --run-index 7 --source CAM_...mp4` 产出通过 `validate` 的清单，分段边界与 Heygo 分段起始一致且末段结束等于 `run.start+duration_s`。✅
3. 时间轴公式、偏移反推、越界夹取、选片规则、清单校验均有单测。✅

**M2 验收**

1. `render manifest.json --out x.mp4 --dry-run` 打印的 ffmpeg 命令正确且不落盘。✅
2. 有 ffmpeg 的机器上 `demo` 产出可播放 MP4，时长等于所选片段时长之和（允许帧对齐误差），HUD 含真实字段。✅（见 `docs/TEST_REPORT.md`）
3. `python -m unittest discover -s tests -p "test_*.py"` 全部通过。✅（96 条）

**总体验收（对应开发原则）**

- Windows 本地可运行：Python 标准库 + ffmpeg，路径处理无 POSIX 假设（已处理反斜杠文件名、字幕相对路径、ffconcat 正斜杠）。✅
- 零第三方运行时依赖、零模型调用。✅
- 不虚构 Heygo 接口/时序/评分；HUD 仅展示真实字段。✅
- 各模块独立可替换：数据层 ↔ 清单 ↔ 渲染层解耦。✅

---

## 8. 风险与待验证

| 风险/待验证 | 影响 | 应对 |
|---|---|---|
| 无真实 Osmo 360 视频（OSV/MP4） | 无法实测真实文件名/容器时长/相机时钟偏移 | 用户 Windows 侧用 `timestamp` 跑一次真实素材，按锚点定 `--clock-offset` |
| 分段结束时间由推算得到 | 段尾可能包含换刃过渡帧（Heygo 不返回结束时间） | 已在文档与 `segment_spans` 注释声明；后续可按人工评价加 `--trim-end` |
| 归档仅 6 趟有 get_run 明细 | 其他 11 趟只能整趟回退 | 需要时通过 Heygo MCP 补归档 `get_run` 到 `data/heygo/days/<date>/runs/` |
| 相机时钟偏移未知 | 不校准则片段错位 | `--anchor-video-s/--anchor-heygo-time` 或 `timestamp` 反推 |
| 全景导出后的 MP4 分辨率/帧率不一 | concat 流复制可能失败 | `render.py` 已自动回退为统一重编码拼接并记 warning |
| Windows 字体缺失（默认 Microsoft YaHei） | HUD 中文显示为方框 | `--font "思源黑体"` 等指定已安装字体 |
| osv2gpx / OSV GPS | 未验证 OSV 是否含 GPS（取决于是否配 GPS 蓝牙遥控器） | M4 再评估，不影响 L1 主线 |
