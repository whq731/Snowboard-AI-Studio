# Snowboard AI Studio — 产品需求与系统设计

版本：v1.0（开发交接稿）｜2026-12-17｜目标平台：Windows 本地工作站

> 本文是需求、架构和验收基线，不代表软件已经安装或实现。P0 为必须交付，P1 为下一阶段，P2 为探索项。项目名、目录、接口、阈值均为建议设计，可在验证后调整。

---

## 1. 项目背景与产品目标

用户使用 DJI Osmo 360（一代）记录单板滑雪，使用 Heygo 记录滑行技术表现，另有滑呗等记录作为可选补充。每次雪日产生大量全景视频，人工寻找高质量连续弯、制作社交短视频和技术复盘成本较高。用户具备前端开发背景，拥有 Windows 电脑及 Intel Mac（macOS 15），可以使用 DeepSeek 等低成本模型，希望将高能力模型用于复杂分析，而非反复处理大量原片。

**产品愿景**：导入当天视频与滑行记录，一键产出高质量滑雪短视频、雪日复盘海报和技术成长报告；尽量本地执行，常规处理不依赖大模型。

### 首版交付与衡量方式

| 目标 | 衡量方式 |
|---|---|
| 减少人工找镜头 | 根据 Heygo 分段数据自动建立候选清单，提供预览、微调及确认 |
| 真实数据驱动 | 所有 HUD 数据可追溯至原始记录，明确整趟/分段峰值，不伪造实时数据 |
| 适合 TikTok | 默认 9:16、30 秒、冰蓝运动 HUD；支持 15/30/60 秒；1080×1920 为基线，2160×3840、60fps 按源片及性能启用 |
| 技术成长 | 生成每趟、每雪日的亮点、诊断、训练重点及历史趋势；评分口径不明时标明限制 |
| 低成本 | 数据归档、匹配、排序、HUD、渲染在本地执行，0 次 LLM 调用也能产出基线视频和模板报告 |
| 可维护 | 每个处理阶段有独立输入输出、缓存、日志、失败恢复；替换全景工具不影响时间同步 |

首版为单用户、离线优先的本地工具，不做多租户、云端原片托管、自动发布 TikTok、实时滑行教练或自研精确三维立刃算法。

---

## 2. 用户工作流与功能需求

1. 选择雪日（默认拍摄地时区），授权 Heygo 或导入已有 JSON；自动归档当天所有记录及历史可读记录。
2. 选择 OSV / 已导出 MP4 / 可选 LRF 文件夹；建立素材索引，不修改原始文件。
3. 查看时间轴匹配结果，必要时通过一个或多个明显事件手工校准时差；标明无匹配、部分覆盖及冲突。
4. 自动列出精彩候选（高分、流畅、完整弯形）和复盘候选（典型诊断）；预览并调整入出点、镜头顺序和取景。
5. 选择成片类型、时长、数据项、音乐（用户提供且有使用权）、导出质量；生成预览与最终 MP4。
6. 生成雪日复盘海报与技术报告，保留原始数据、剪辑清单及项目配置，以便重渲染及长期对比。

| ID | 功能 | 优先级 | 说明 |
|---|---|---|---|
| FR-01 | Heygo 数据归档 | P0 | 支持授权客户端及 JSON 离线导入，分页、去重、补抓 |
| FR-02 | 视频索引与校准 | P0 | ExifTool/ffprobe、时间区间匹配、手动 offset |
| FR-03 | 分段精选 | P0 | 可解释规则评分、候选列表、片段预览及人工修剪 |
| FR-04 | 全景处理 | P0 | 开源 OSV 直转（dji-osv-converter / osvcut 等）为主路线；DJI Studio 改为可选兜底；接收已取景 MP4；全景 MP4 可经 v360 取景 |
| FR-05 | 短视频与数据 HUD | P0 | 竖屏、分段统计、字幕、片尾数据卡、可选慢放 |
| FR-06 | 雪日复盘 | P0 | 本地模板报告及 9:16 PNG 海报；照片可替换，其他区域保持不变 |
| FR-07 | AI 文案和视觉复筛 | P1 | DeepSeek 文本；视觉模型仅分析候选关键帧 |
| FR-08 | 自动取景与单弯检测 | P1 | 本地姿态/跟踪或经验证的 osvcut；允许人工修正 |
| FR-09 | 实时遥测/三维刃角 | P2 | 仅在真实时序数据或经验证的视觉估算能力可用时启用 |

---

## 3. 数据源现状与约束

### 3.1 Heygo MCP

根据用户转交的实际探测结果，已授权通道可调用两个工具；未取得服务端完整 tools/list 的独立验证，候选名称探测不等于穷尽所有工具。开发时以实际授权客户端公布的工具清单为准。

- MCP 地址：`https://mcp.heygoai.cn`；Streamable HTTP；OAuth 2.1。
- `get_day(date, cursor)`：报告称 50 趟/页，需按实际返回 cursor 分页。
- `get_run(run_id)`：整趟、segments、report、notes。

用户探测显示最近约 10 个雪日可读（当时最早 11-29），属观察值，不视为永久 SLA。优先备份全部可读历史。

已有：开始时间（秒级 ISO8601，含时区偏移）、整趟时长、距离、落差、最大速度/立刃、弯数、IQ 及四维、分段起始时间与统计、分段诊断及课程建议、报告。

未确认可用：逐弯时间与评分、前后刃独立数值、连续速度/角度、换刃事件、GPS/IMU。已探测工具未返回这些字段；Pro 是否开放更多数据未知。

**约束**：

- `score_version=unknown`；IQ 可以超过 100；整趟 IQ 聚合语义未知，不当作平均分；不得无条件跨版本比较。
- `requires_pro`、`null`、缺失、`0` 必须区分。
- 分段落差不直接累加；`tempo=0` 不解释为没有转弯。
- 分段结束时间由下一段开始或整趟结束推算，是候选窗口而非精确边界；可能存在间隙或重叠，不能据此定位某个具体错误弯。

### 3.2 Osmo 360 一代

- 原始 OSV 必须保留；不把文件系统创建/修改时间视为拍摄开始时间。
- 使用 ExifTool 提取日期、时长及可能的私有元数据；ffprobe 检查流、PTS、帧率、编码和色彩信息。文件名时间作为交叉核验或降级来源。
- 专业 SMPTE 时间码并非必要条件；需要的是可靠的原片第一帧绝对时间与导出映射。相机是否写入可用绝对时刻、时区及实际误差待真实文件验证。
- 不依赖 GPS 遥控器或 GPS 数据。若有遥测也仅作可选校准；自拍杆上的相机 IMU 不等同于雪板立刃角度。
- DJI Studio 导出可能丢拍摄时间；通过素材索引及 sidecar JSON 保存对应关系，而非强制注入 MP4。注入 CreationDate 可作为可选便携功能。
- LRF 若存在可用于低清预览，需验证其与 OSV 时间轴是否一致。原始双鱼眼 OSV 不能未经验证直接当作等距柱状全景 MP4。

### 3.3 已知样例（回归基线）

2026-12-15 第 7 趟（用户提供），run_id `073ed983-c281-702f-eb52-784554f49fd8`。开始 12:18:50+08:00，时长 157.36s，45 弯，987.68m，落差 152.52m，IQ 117，最大立刃 51.1°，最高速度 36.1km/h。

| 段（从 1 计） | 相对滑行秒数（推算） | IQ | 峰值刃角 | 峰值速度 | 弯数 | 时机 / 施压 / 流畅 / 一致 |
|---|---|---|---|---|---|---|
| 1 | 0–50 | 92 | 26.5° | 24.7 | 14 | 89.2 / 78.6 / 101.2 / 83.2 |
| 2 | 50–85 | 110 | 37.3° | 26.0 | 8 | 111.8 / 104.8 / 119.6 / 98.8 |
| 3 | 85–119 | 117 | 41.4° | 36.1 | 11 | 118.1 / 101.9 / 116.2 / 98.8 |
| 4 | 119–157.36 | 109 | 51.1° | 36.1 | 12 | 121.8 / 103.9 / 124 / 103.3 |

第 1 段弯形不对称 10/14；第 2 段甩板尾 3/8，报告称集中在前刃。第 3 段 IQ 最高，第 4 段立刃峰值、流畅性最高。四段 technique 均为 skidding，文字报告提到后半程走刃，报告应保留这一差异，不直接认定纯刻滑。分段落差之和 273.36m 与整趟不同；整趟 tempo=0，若自行计算 45/157.36×60≈17.16 弯/分钟，应标为派生值。

---

## 4. 总体架构

```mermaid
flowchart TD
    H[Heygo MCP / JSON] --> A[原始归档与标准化]
    V[OSV / MP4 / LRF] --> B[素材索引与时间校准]
    A --> C[分段评分与候选窗口]
    B --> C
    C --> D[全景处理适配器 / 代理预览]
    D --> E[画面复筛 / 用户确认]
    E --> F[剪辑清单 EDL]
    A --> G[复盘与 HUD 数据]
    F --> R[FFmpeg + Remotion]
    G --> R
    R --> O[MP4 / PNG / 报告]
```

平台决策：Windows 原生运行视频处理及 GUI 工具，Mac 仅为可选控制端。首版 CLI 优先，随后增加 React 本地 Web UI（FastAPI 可选）。单机 SQLite + 文件系统，无需 Docker、Redis、Kubernetes 或外部数据库。默认服务绑定 127.0.0.1；跨设备访问需显式配置认证及防火墙，不暴露公网。

| 模块 | 建议技术 | 职责与边界 |
|---|---|---|
| acquisition | Python / MCP 客户端 | OAuth 授权、分页、原始响应缓存；失败可手工导入 |
| catalog | ExifTool、ffprobe、SQLite | 素材指纹、日期、流信息、源到导出映射 |
| sync | Python datetime / zoneinfo | UTC 归一化、校准、区间交集、置信度 |
| select | Python | 可解释排序、去重、候选窗口及质量标记 |
| panorama | DJI Studio / FFmpeg v360 / 可选 osvcut | 拼接、校平、取景；不负责绝对时间同步 |
| vision | OpenCV / 可选本地姿态模型 | 模糊、遮挡、人物跟踪；结果需样片验证 |
| editor | Python + FFmpeg | EDL、裁切、速度变化、音视频合成 |
| graphics | FFmpeg / Remotion + React | HUD、字幕、片尾、模板海报 |
| analysis | 模板 / DeepSeek / 高能力模型 | 仅接收必要字段，生成技术复盘，保留事实出处 |

---

## 5. 数据模型与存储

原始文件不可变；派生文件、元数据和模型结果可重建。SQLite 开启外键，事务写入，迁移版本化，路径使用 Path 对象。原始响应保留完整 UTF-8 JSON（含 notes、未知字段）。

| 实体 | 关键字段（建议） |
|---|---|
| snow_day | date, timezone, source, fetched_at, raw_path |
| run | run_id PK, day_id, start_utc, duration_ms, iq, score_version, metrics_json, raw_path |
| segment | run_id + index PK, start_utc, end_utc_inferred, boundary_source, metrics_json, diagnosis_json, highlight_json |
| asset | asset_id, path, fingerprint, kind, start_utc, start_source, uncertainty_ms, duration_ms, fps, projection, probe_json |
| asset_mapping | source_id, derivative_id, source_in_ms, source_out_ms, derivative_origin_ms, rate, mapping_status |
| calibration | id, device/session, anchor_pairs, offset_ms, drift, residual_ms, confidence, version |
| candidate | id, segment_key, asset_id, in_ms, out_ms, purpose, score, evidence_json, status |
| project / job | id, date, preset, EDL_path, input_hash, state, progress, error, output_paths |

```text
snowboard-ai-studio/
  configs/                 # 默认参数、渲染预设，不含密钥
  src/                     # acquisition/catalog/sync/select/panorama/editor/analysis
  renderer/                # React / Remotion 模板（可选）
  data/raw/heygo/YYYY-MM-DD/day.json
  data/raw/heygo/YYYY-MM-DD/runs/<run_id>.json
  data/catalog.sqlite
  media/original/          # 或外置 SSD 路径引用
  media/proxy/
  media/derived/
  projects/<id>/edl.json
  output/YYYY-MM-DD/
  tests/fixtures/
  logs/
```

历史归档应在授权后优先执行；同一 run_id 更新时保留响应版本或内容哈希，防止报告生成状态变化导致历史覆盖。备份 raw 与数据库，媒体可单独备份。

---

## 6. 时间同步与校准（核心）

### 6.1 算法

所有绝对时间转 UTC；展示按雪场时区。若元数据无时区，不自动假定 UTC 或本机时区，要求用户指定并记录来源。定义 `delta_ms = Heygo事件绝对时刻 - 相机记录的同一事件绝对时刻`。相机校正起点 `C = camera_start + delta`。某 Heygo 事件在原片的相对位置 `s = H - C`。视频覆盖区间为 `[C, C+duration)`。候选区间与视频覆盖区间求交，支持跨文件切分及无匹配提示。

示例：相机记录开拍 12:18:30+08:00，假设 delta=0，则第 3 段在原片 105–139s，第 4 段 139–177.36s（假设原片覆盖完整区间）。若 delta=+2s，第 3 段为 103–137s。不得用绝对值抹掉符号。

### 6.2 校准流程

- 核验文件名、`Keys:CreationDate`、`QuickTime CreateDate` 与视频时长；检查时区和跨日情况。
- 选择能在两个来源中独立定位的同一事件，例如明确可核验的滑行开始/结束或人工同步标记。Heygo 没有摔倒/急停事件时间时，不能凭视频单方面求准确 offset。
- 至少两处锚点（尽量雪日开始和结束）检查残差；若差异明显，用分会话偏差或拟合线性漂移，保存校准证据；缺少锚点则标低置信度。
- 预览候选前后几秒，允许微调。工程目标为分段匹配误差约 1–2s（需样片实测），不承诺亚秒或帧级同步。
- 记录导出裁切、变速及 PTS 偏移。对于源区间 `a` 起点、播放速度 `r`，成片区间从 `T` 开始时，源时间 `s = a + (t-T)*r`。若源发生非线性变速则采用分段映射。
- 不要求重写 MP4 元数据；如使用 `inject.py`，应对副本操作并检查时区、第一帧时间语义。快切使用关键帧时须验证误差；最终精切解码重编码并验证实际时长。

---

## 7. 精彩镜头选择策略

### 7.1 规则引擎（P0）

先按 Heygo 数据筛选，再做视频复筛。以同一评分版本/同一雪日可比较记录为候选集合；四维和 IQ 不直接假定百分制。建议以集合内百分位归一化 `N(x) ∈ [0,1]`，缺失指标按可用权重重新归一化；样本极少或版本不明时仅作同趟候选排序，输出排序依据。

精彩候选建议初始权重：0.30 IQ + 0.25 流畅性 + 0.20 立刃峰值 + 0.15 时机 + 0.10 一致性（各自 N 值）。不以速度为目标，不鼓励追求极限刃角。对典型错误段、遮挡、模糊、静止酌情降权；所有权重可配置，不是 Heygo 官方算法。

复盘候选优先诊断严重度、影响比例、反复出现及可视性；诊断缺失不代表零错误。第 2 段甩尾 3/8 只能标为该分段诊断，不能声称某一帧就是错误动作。

同类候选做时间重叠去重及跨趟多样性控制。每个分段先给全窗口，再用预览挑 3–8 秒连续动作；若没有视觉能力，使用人工确认而不是把高分段内任意秒数宣称为最佳单弯。

示例：第 3、4 段优先精选，第 1、2 段优先技术复盘。第 3 段不一定在画面上比第 4 段好看。

### 7.2 画面复筛（P0 人工 / P1 自动）

低分辨率代理或低分辨率取景视图进行抽帧、亮度/清晰度及人物可见性检测；不直接在双鱼眼画面上假定姿态模型可用。自动取景需满足人物不出框、水平稳定、雪板可见，镜头移动平滑。局部动作分析按需提高抽帧率，关键帧附原片秒数。摔倒、碰撞、他人面孔等可由用户排除。实际准确率用标注样片评测，不预设成功。

---

## 8. 视频、HUD、海报与报告

### 8.1 成片产品

| 类型 | 建议长度 | 内容 |
|---|---|---|
| TikTok 精彩集锦 | 15–60s（默认 30s） | 1–2s 开场、多个连续动作、慢放可选、冰蓝数据卡、结尾雪日总结 |
| 技术复盘视频 | 60–180s | 好坏分段对照、分段诊断、动作慢放、训练提示；错误定位需人工或视觉确认 |
| 雪日成长版 | 30–60s | 多雪日画面与可比指标对照；未知版本不直接比较 IQ |
| 雪日复盘海报 | 1080×1920 PNG | 真人照片、滑行趟数/里程/峰值、技术亮点、待改善点、训练计划 |

默认 MP4 H.264 + AAC、yuv420p、竖屏 1080×1920、源片帧率适配；4K 竖屏及 60fps 为可选，不通过简单插帧声称原生 60fps。检查源 HDR/色域，必要时正确转 SDR；成片时长及音画同步以 ffprobe 和实播验收。HUD 避让人物雪板及平台界面遮挡区域，提供可配置安全边距。音乐由用户提供或使用明确许可素材，不自动发布。

### 8.2 HUD 数据可信规则

现阶段只显示「本段最大立刃」「本段最高速度」「本段 IQ」「整趟最大值」等聚合统计。若只剪分段的一小部分，应标明统计来自原分段而不是剪出片段的测量值。允许卡片入场动画、数字视觉动画，但不可伪造随动作变化的实时角度或曲线。未知值隐藏或显示“暂无”。单弯/实时数据显示由能力开关控制，只有真实带时间戳序列或经过验证且明确标注估算值才能启用。

海报默认沿用用户偏好的冰蓝运动风格；允许只替换用户照片，不改变模板文字、图表、数据和版式。报告以 Heygo 诊断为依据，区分原始事实、模型推断、训练建议；训练重点包括前脚引导、渐进立刃、完整弯形、前后刃节奏，不将高角度或高速度当作进阶的唯一目标。报告可离线模板生成，AI 仅增强文案。

### 8.3 剪辑清单（EDL）示例

```json
{
  "schema_version": 1,
  "preset": "tiktok_30s",
  "date": "2026-12-15",
  "canvas": {"width": 1080, "height": 1920, "fps": 30},
  "clips": [{
    "asset_id": "sample_asset",
    "run_id": "073ed983-c281-702f-eb52-784554f49fd8",
    "segment_index": 2,
    "source_in_s": 105,
    "source_out_s": 112,
    "timeline_in_s": 0,
    "playback_rate": 1.0,
    "view": {"yaw": 0, "pitch": 0, "fov": 90},
    "stats_scope": "source_segment",
    "hud": {"iq":117,"max_edge_angle_deg":41.4,"max_speed_kmh":36.1},
    "boundary_source": "inferred",
    "review_status": "pending"
  }]
}
```

以上是示例，不是已验证的最佳 7 秒。假设相机开拍 12:18:30、偏差为零，素材及取景参数尚未实际确认。渲染器不得把示例固定写进生产逻辑。

---

## 9. Windows 部署与工具选择

先检查硬件、系统、磁盘和现有软件，不假定 NVIDIA 或 CUDA 已安装。在 PowerShell 执行：

```powershell
Get-CimInstance Win32_OperatingSystem | Select-Object Caption,Version
Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores
Get-CimInstance Win32_VideoController | Select-Object Name
Get-CimInstance Win32_ComputerSystem | Select-Object TotalPhysicalMemory
Get-PSDrive -PSProvider FileSystem
nvidia-smi  # 仅 NVIDIA 环境；失败则检查显卡/驱动
```

基础依赖：Git、Python（选依赖兼容版本，建议先验证 3.11/3.12）、FFmpeg/ffprobe、ExifTool；**DJI Studio 不再是强制依赖**（降级为可选对照/兜底）。Node.js LTS 和 Remotion 在 HUD 模板阶段安装。OpenCV、PyTorch（CUDA 版，OSV 开源直转路线必需）、姿态模型、Java/SikuliX 按实际路线选装。用虚拟环境及 lockfile 固定版本，官方渠道获取安装包；先检测现有版本，不盲目覆盖，不自动提权安装。

```powershell
python --version
ffmpeg -version
ffprobe -version
exiftool -ver
node --version
ffmpeg -hide_banner -encoders | Select-String 'nvenc|qsv|amf|libx264'
python -m venv .venv
# 可直接调用 .venv\Scripts\python.exe，避免修改全局执行策略
```

| 全景路线 | 决策（2026-12-17 按 Windows 实机实测更新，详见 `docs/OSV_OPENSOURCE_EVAL.md`） |
|---|---|
| **dji-osv-converter**（zindello） | **首选 360° 全景直转**：纯 Python + PyTorch CUDA，OSV → 等距柱状 MP4（拼接 + RockSteady + HorizonLevelling，10-bit HEVC，保留音频），不依赖 DJI 软件。实测：RTX 4060 Ti 8GB 上 4K 输出 30s（1500 帧）138.8s（11.1 fps）；8K 10-bit 3.4 fps。⚠️ 仓库**无 LICENSE 文件**（默认保留所有权利），集成前须取得作者授权；对非 8K 录制（如 3000×3000）需把 3840 校准内参按比例缩放到实际流尺寸（本地 4 行补丁，见评估文档） |
| **osvcut**（ezshrimps） | **首选 9:16 竖屏直出**：OSV → 指定 yaw/pitch/fov 的竖屏 MP4（flow 接缝 + IMU 水平校正 + NVENC），JSON spec 驱动，适合无人值守；Apache-2.0。实测 1080×1920@50 7s（350 帧）<1 分钟。研究原型，需 Python 3.10+/NVIDIA/CUDA 版 PyTorch/ffmpeg nvenc |
| OpenOSV（Kemerd） | P1 备选：Apache-2.0；强项是 Premiere Pro / DaVinci Resolve / VEGAS 插件与 `osvtool` CLI 源码；Release 仅有 NLE 插件包，无预编译 CLI；本机缺 MSVC/CMake/CUDA Toolkit 未实测，需装构建工具链后再评估 |
| DJI Studio | **可选兜底/官方效果对照**（不再是强制依赖）；仅当开源工具质量不达标或需要官方导出基线时使用 |
| dji-osv2mp4 | 不采用：依赖 DJI Studio + SikuliX 模拟鼠标点击，脆弱且非后台自动化 |
| FFmpeg v360 | 对已拼接且投影已知的全景素材程序化取景；不替代厂商拼接/防抖 |

参考仓库（供 Windows 端自行核验版本与许可证）：

- https://github.com/zindello/dji-osv-converter
- https://github.com/ezshrimps/osvcut
- https://github.com/Kemerd/OpenOSV
- https://github.com/exodustw/dji-osv2mp4
- https://exiftool.org/ · https://ffmpeg.org/ · https://www.remotion.dev/docs/

GPU 编码先实际执行短片测试，NVENC 可用才启用，失败回退 libx264 或降低分辨率。代理与最终渲染分离；避免重复全量 8K 转码（OSV 工具支持按帧/按秒局部渲染：`--start/--count` 或 `in/out`），磁盘不足时停止并提示，不删除原片。DJI Studio GUI 自动化只能在用户授权的交互桌面运行，不假定可无头运行。

---

## 10. 低 Token 策略与安全设计

- MCP 数据获取直接由授权客户端或程序执行，不让 LLM 中转整个响应；缓存按日期/run_id/内容哈希，失败重试使用退避，分页循环保护，不猜测调用限额。
- Python 完成归档、时间同步、候选评分；FFmpeg/Remotion 完成剪辑、HUD；本地 CV 推理无 API Token（仍有算力成本）。
- DeepSeek 优先处理摘要、字幕、复盘文案；高能力视觉模型只用于少量候选。每次调用附指标定义、时间戳、数据范围及不可虚构约束，输出结构化 JSON 并校验。
- 默认离线模式，不上传视频/照片/运动记录；用户显式启用模型后才发送必要摘要或关键帧。建议初始限制每雪日最多 24–48 张候选关键帧、文本输入 8k tokens、输出 2k tokens，均为可调整预算而非实测用量；超预算使用本地结果，记录实际调用量和费用（以供应商账单为准）。
- OAuth 通过受支持的登录授权流程，不读取或解密 WorkBuddy 等客户端凭据。密钥放 Windows 凭据管理器或进程环境，不写配置/日志/仓库，不将 token 交给模型；401 提示重新授权。无法安全接入时使用离线 JSON。
- 仅使用只读 Heygo 权限；原始素材只读，派生输出到新目录；禁止执行数据或模型返回的任意命令。子进程使用参数数组、限制路径及超时；校验文件类型与大小。对外分享前检查位置隐私及他人画面。

---

## 11. CLI、任务编排与界面（建议契约）

下列是待实现的 CLI，不是现有工具命令；每个子命令均可独立重跑。

```powershell
python -m snowboard archive --date 2026-12-15
python -m snowboard ingest --heygo-json D:\snow\heygo --media D:\snow\osv
python -m snowboard sync --date 2026-12-15
python -m snowboard select --date 2026-12-15 --preset tiktok_30s
python -m snowboard preview --project <id>
python -m snowboard render --project <id> --offline
python -m snowboard recap --date 2026-12-15 --offline
```

任务状态：`queued → indexing → syncing → selecting → needs_review → rendering → verifying → done`；任何阶段可 `failed/canceled`，保存阶段产物和错误，重试不覆盖原始输入。使用输入指纹、参数、工具版本作为缓存键。初期单渲染 worker，防止显存/磁盘争抢。

P1 Web UI：雪日列表、素材匹配时间轴、校准对话框、候选预览、取景/入出点编辑、HUD 选项、渲染进度、输出目录。可选本地 API：`GET /days`、`GET /runs/{id}`、`POST /projects`、`POST /projects/{id}/sync`、`POST /projects/{id}/render`、`GET /jobs/{id}`。API 仅接受合法本地项目引用，不允许客户端执行任意 shell。

---

## 12. 开发里程碑与验收

| 阶段 | 交付 | 验收 |
|---|---|---|
| M0 环境与数据验证 | 环境报告、历史归档、真实 OSV 元数据与样片 | 明确拍摄时间来源及偏差；原始 JSON 不丢失；无需泄露凭据 |
| M1 时间同步 | SQLite、素材索引、校准 CLI、候选 EDL | 样例四段边界正确；偏差正负、跨日、缺片、多片覆盖测试通过 |
| M2 最小成片 | 开源 OSV 直转 / 已导出 MP4 输入、FFmpeg、基本 HUD | 30s 竖屏可播 MP4，数值与原始分段一致，峰值标签准确；无模型也可运行 |
| M3 雪日工作流 | 预览确认、海报、模板报告、缓存与失败恢复 | 导入后按流程产出；照片替换不改变其他设计；重复运行复用已有产物 |
| M4 自动化增强 | Remotion 动画、本地视觉、可选 AI、全景适配器 | 对标人工选镜；明确量化误差、渲染时间、API 用量，失败能降级 |
| M5 研究 | 单弯估算、实时数据接口探索 | 只有来源或验证精度满足要求才上线；无真实时序不提供伪实时 HUD |

### 核心测试用例

- 样例 run 45 弯、IQ 117；第 3 段 85–119s，第 4 段 119–157.36s（相对滑行时间）；相机提前 20s 且 offset=0 时映射 105–139s / 139–177.36s。
- offset=+2s 时第 3 段映射 103–137s；负 offset、时区 +08:00、跨午夜均正确。
- 视频缺失/仅覆盖部分窗口、多个相邻文件、重复素材、无时区、无拍摄时间时不静默猜测。
- tempo=0、score_version unknown、分段落差不一致、requires_pro、缺失诊断、分页重复、OAuth 过期均有处理。
- 成片 EDL 变速后的 HUD 与来源区间匹配；帧率、画幅、音画同步、时长、中文字体、无模型渲染正常。
- 任何峰值不被标成实时值；诊断不被标成未经确认的具体单弯；没有授权不联网发送个人数据。
- 性能报告记录真实机器、源分辨率/编码、输出时长、耗时、峰值磁盘空间、GPU/CPU 模式、API 调用次数；暂不制定未经硬件验证的渲染 SLA。

---

## 13. 交接给 Windows AI 开发助手的执行指令

1. 将本文保存为项目根目录的 DESIGN.md。请按 M0 → M1 → M2 顺序开发，不要一次性实现全部模块。
2. 先读取本文，检查 Windows 硬件、软件、磁盘和当前工作目录，输出实际环境清单与阻塞项；不要假定 NVIDIA、CUDA、DJI Studio 已安装。
3. 检查现有 Heygo 授权通道或用户导出的 JSON，优先归档历史记录；不要解密现有客户端凭据、虚构 MCP 接口或输出 token。
4. 请求用户选择一份 2026-12-15 对应 OSV/MP4 文件（若已在工作区则直接使用），提取元数据，核对第一帧时间、时区、时长，生成校准报告。
5. 创建最小 Python 工程、SQLite schema、样例 fixture、时间同步/候选筛选单元测试与 EDL。提供 README、依赖锁定、启动命令。
6. 先使用已导出的普通 MP4 跑通 30 秒竖屏基线，叠加真实分段 HUD；若缺少实际素材，使用明确标记的合成测试视频验证渲染，不宣称用户实际成片已完成。
7. 逐阶段提交可运行代码、测试结果、产物路径、错误日志及下一步。涉及安装、授权、系统变更时按用户权限要求执行。

最终验收原则：先让真实样片跑通，保证数据真实、时间可追溯、结果可重复，再扩展全景自动取景与高级视觉能力。

---

## 14. 待确认事项

Windows CPU/GPU/显存/内存/可用 SSD、开源 OSV 工具（dji-osv-converter/osvcut/OpenOSV）在真实素材上的质量与性能对比、Heygo 批量历史范围与 Pro 能力、首批视频/滑行的可校准事件、模型 API 选择与预算、音乐及分享语言偏好。本文基于对话中用户提供的 JSON 和探测摘要编写，未独立读取 heygo_capability_probe.md、未运行第三方源码或实际 Windows 环境；开源 OSV 工具的实机测试结果见 `docs/OSV_OPENSOURCE_EVAL.md`（2026-12-17 更新）。所有外部工具兼容性、性能和许可证应在 M0 复核。
