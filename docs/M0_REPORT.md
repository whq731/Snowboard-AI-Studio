# M0 报告：环境检查、技术选型与阻塞项

> 日期：2026-12-17
> 范围：M0 第 1–7 项（环境检查 / 工具链 / Heygo 授权与能力 / 归档 / 仓库初始化 / 真实 OSV 时间验证 / 报告）

---

## 0. 结论摘要

| M0 项 | 状态 | 结论 |
|---|---|---|
| 1 硬件检查（CPU/GPU/显存/内存/磁盘） | ✅（macOS 实测） / ⏳（Windows 待跑脚本） | 本会话机器：i7 四核 12 线程 / 16GB / 磁盘剩 20.8GB / 无 NVIDIA GPU |
| 2 软件检查（Python/Git/FFmpeg/ExifTool/DJI Studio/Node.js） | ✅（macOS 实测） | Python 3.13、Git 2.50、FFmpeg（含 libx264 + subtitles）可用；ffprobe / ExifTool / DJI Studio 缺失，均有降级路径 |
| 3 Heygo MCP 授权及数据能力 | ✅ | OAuth 授权有效；能力仅 **分段级 L1**（2 个工具、无单弯、无时序） |
| 4 归档历史雪日数据 | ✅ | 归档 **10 个雪日 / 132 趟** + 6 趟 `get_run` 明细 |
| 5 项目目录 / Git / 基础环境 | ✅ | 仓库结构、`pyproject.toml`、零依赖、零安装入口就绪 |
| 6 真实 Osmo 360 视频时间轴验证 | ⛔ **阻塞** | 当前环境无任何 .OSV / 导出 MP4 素材，需 Windows 侧提供并运行 `timestamp` |
| 7 报告（本文件） | ✅ | 技术选型与阻塞项见下 |

---

## 1. 执行环境说明（如实披露）

本次开发会话在 **macOS 15.7.5（Intel i7-9750H，16GB）** 上执行，**不是 Windows 机器**。因此：

- 「检查当前 Windows 的硬件与软件」改为两步：
  1. 在交付物中提供跨平台检查命令 `python snowboard.py env-check`（或 `python scripts/check_env.py`），Windows 上克隆后一条命令即可产出同样格式的报告；
  2. 下文记录本会话实测结果，Windows 侧结果待用户本地跑完后覆盖「Windows 实测」小节。
- 代码按 Windows 优先编写：文件名反斜杠兼容、字幕滤镜只传相对文件名、ffconcat 路径统一正斜杠并正确处理单引号。

---

## 2. 第 1 项：硬件检查

### 2.1 本机实测（macOS）

```
系统: macOS-15.7.5-x86_64 (x86_64)  is_windows=False
Python: 3.13.12
CPU: i386（platform.processor() 在 macOS 返回架构名）  (12 逻辑核)
内存: 16.0 GB
磁盘: 仓库所在卷 总计 233.5 GB / 可用 20.8 GB
GPU: 未检测到（无 nvidia-smi / 非 Windows）
```

### 2.2 Windows 侧检查项（`env-check` 已覆盖）

| 指标 | Windows 采集方式 |
|---|---|
| CPU | `platform.processor()` + `os.cpu_count()` |
| 内存 | `kernel32.GlobalMemoryStatusEx`（`ullTotalPhys`） |
| 磁盘 | `shutil.disk_usage(仓库目录)` |
| GPU / 显存 | 优先 `nvidia-smi --query-gpu=name,memory.total,driver_version`；无 NVIDIA 时回退 `Get-CimInstance Win32_VideoController`（注意 `AdapterRAM` 为 32 位字段，>4GB 显存可能显示不准，仅作参考） |

> 为什么关心 GPU：M2 主线渲染只用 CPU 的 libx264，**没有 GPU 也能跑通**；GPU 只影响后续是否启用 `h264_nvenc` 或 osvcut 的 CUDA 加速（预留，不阻塞）。

**Windows 实测**（2026-12-17，Windows 11 10.0.26300，仓库位于 `F:\Snowboard-AI-Studio`）：

```
系统: Windows-11-10.0.26300-SP0 (AMD64)  is_windows=True
Python: 3.13.14
CPU: Intel64 Family 6 Model 158 Stepping 10, GenuineIntel  (6 逻辑核)
内存: 31.9 GB
磁盘: F: 总计 431.5 GB / 可用 140.6 GB
GPU: NVIDIA GeForce RTX 4060 Ti  显存≈8188 MB  [nvidia-smi]

[OK ] FFmpeg 9.1-full_build（winget install Gyan.FFmpeg，含 libx264=True / subtitles(libass)=True）
[OK ] ffprobe
[OK ] Git 2.55.0 / Node.js v22.23.4 / Python 3.13.14
[缺失] ExifTool / DJI Studio（均为可选）
```

GPU 支持 `h264_nvenc`（RTX 4060 Ti），后续做 4K 性能优化时可直接走 P1 的 NVENC 分支。

---

## 3. 第 2 项：软件检查

### 3.1 本机实测

| 软件 | 状态 | 版本 / 路径 | 说明 |
|---|---|---|---|
| Python | ✅ | 3.13.12 | 满足 `>=3.10` |
| Git | ✅ | 2.50.1 | 已配置用户、SSH 可推送到 GitHub |
| FFmpeg | ✅ | N-92718（2018 构建） | `libx264=True`、`subtitles(libass)=True`，HUD 烧录可用 |
| ffprobe | ❌ | — | 可选；缺失时 `timestamp` 回退 `ffmpeg -i` 解析 Duration，`plan` 的时长探测可为空（不夹取） |
| ExifTool | ❌ | — | 可选；本阶段不写任何媒体元数据（不回灌），不需要它 |
| DJI Studio | ❌ | — | 可选；仅用于把原始 .OSV 导出为 MP4，Mac 上未安装，Windows 侧用户自行安装 |
| Node.js | ✅ | v22.23.4 | 主链路不需要（HUD 用 ASS 而非 Remotion），仅未来接 osvcut 时需要 |

### 3.2 Windows 安装建议

```powershell
winget install -e --id Python.Python.3.12      # 或 3.11 / 3.13
winget install -e --id Git.Git
winget install -e --id Gyan.FFmpeg             # 自带 libx264 + libass（subtitles 滤镜）与 ffprobe
winget install -e --id exiftool.exiftool       # 可选
# DJI Studio：DJI 官网下载安装（仅导出 .OSV 时需要）
```

安装后重新打开终端，`python snowboard.py env-check` 中 FFmpeg 应显示 `libx264=True  subtitles(libass)=True`。

---

## 4. 第 3 项：Heygo MCP 授权与数据获取能力

### 4.1 授权状态

- 已通过 OAuth 2.1 + PKCE 完成授权（电脑端），**授权有效**，本会话内成功调用 `get_day` / `get_run` 完成归档。
- 凭据由 WorkBuddy 连接器加密保管（`~/.workbuddy/connectors/.../.credentials.v3.json`），**未写入仓库**。
- 运行时不联网：本项目只读 `data/heygo/` 本地归档，Token 消耗为 0。

### 4.2 能力实测结论（详见会话内 `heygo_capability_probe.md`）

| 能力 | 结论 |
|---|---|
| 工具清单 | 仅 2 个：`get_day(date, cursor)`、`get_run(run_id)` |
| 雪日/趟/分段指标（IQ、四维、立刃峰值、速度峰值、弯数、节奏、半径、落差、distance） | ✅ 已验证支持 |
| 分段 `diagnosis` / `highlight` | ✅ 已验证支持（部分带 `requires_pro` 的 notes 字段需 Pro） |
| **单弯级数据 / 逐弯时间戳** | ❌ **明确不支持**（只有分段 `turn_count` 聚合） |
| **带时间戳的连续立刃/速度时序（≥10Hz）** | ❌ **明确不支持**（只有标量峰值/均值） |
| 换刃事件 | ❌ 不支持 |
| 分段结束时间 | ❌ 不返回 → 用 `seg[i].end = seg[i+1].start`、末段 `run.start + duration_s` 推算 |
| 历史范围 | 可读最近 10 个雪日（最早 2026-11-29）；`history_truncated=false` |
| 时间戳 | 秒级 ISO8601 `+08:00`；`score_version` 恒 `unknown` |
| 设备型号 | `get_run.run` 字段未包含设备信息；`get_day` 头部也无设备字段 |

**对成片能力的直接影响**：可实现 **L1 分段级**；L2（单弯）与 L3（实时遥测曲线）数据源缺失，不做，且禁止用分段峰值伪造曲线。

---

## 5. 第 4 项：归档 Heygo 历史雪日数据

### 5.1 归档结果

```
data/heygo/
├─ index.json
└─ days/
   ├─ 2026-12-15.json   17 趟（最佳 IQ 117）  + runs/ 6 趟明细
   ├─ 2026-12-13.json   19 趟
   ├─ 2026-12-11.json   11 趟
   ├─ 2026-12-10.json   14 趟
   ├─ 2026-12-06.json   17 趟
   ├─ 2026-12-04.json   12 趟
   ├─ 2026-12-03.json   12 趟
   ├─ 2026-12-01.json    9 趟
   ├─ 2026-11-30.json   13 趟
   └─ 2026-11-29.json    8 趟
合计：10 个雪日 / 132 趟；明细 6 趟（2026-12-15 第 7/10/12/15/16/17 趟）
```

明细文件（`days/2026-12-15/runs/<run_id>.json`）：

| 趟 | run_id | IQ | 分段数 |
|---|---|---|---|
| 7 | `073ed983-c281-702f-eb52-784554f49fd8` | 117 | 4 |
| 10 | `cba860ba-3b3c-4c49-7eaa-a9525dee987a` | 114 | 2 |
| 12 | `0d8fa414-6e12-b950-fc35-d4b30c19c152` | 114 | 2 |
| 15 | `78d87d8b-6be9-6392-69e8-d110275faf74` | 113 | 3 |
| 16 | `a5dbe4cd-ce56-20ea-ed2c-d844b0c4e190` | 114 | 5 |
| 17 | `f3dbaa69-f51f-8aa2-eb4d-b46db7b63831` | 115 | 5 |

### 5.2 归档规范与校验

- 内容为 MCP 原始返回**原样保存**，仅顶层增加 `archive: {source, fetched_at}` 溯源字段；未改写任何数值（第 7 趟 `distance_m` 曾因手工落盘笔误为 999.59，已按 `get_day` 值 999.58 修正）。
- 校验：10 个雪日文件均可 `json.load`；`run_id` 与明细文件名一一对应；`archive-index` 统计 = 10 天 / 132 趟（与 `get_day` 各日 `run_count` 求和一致）。
- `.gitignore` 排除 `*.OSV`、`*.osv`、`raw_media/`、`media/`、`out/`：归档 JSON 入库，视频素材不入库。

---

## 6. 第 5 项：项目目录、Git 仓库与基础开发环境

- 仓库：`https://github.com/whq731/Snowboard-AI-Studio`（`main` 分支）；克隆时仅有一行 README，**DESIGN.md 缺失**，已按本会话确认的架构重建（见 `DESIGN.md` 头部说明）。
- 基础环境：`pyproject.toml`（setuptools，`requires-python >=3.10`，`dependencies = []`，console script `snowboard-studio`）；根目录 `snowboard.py` 零安装入口。
- 代码结构：`models / timeline / heygo_archive / selector / manifest / hud / ffmpeg_cmd / render / envcheck / demo / cli` 共 11 个模块 + 9 个测试文件 96 条单测。
- 测试命令：`python -m unittest discover -s tests -p "test_*.py"`。

---

## 7. 第 6 项：真实 Osmo 360 视频验证 —— ⛔ 阻塞

### 7.1 阻塞原因

当前环境**没有任何真实素材**：

- 工作区与常见目录均无 `.OSV` 文件，也没有 DJI Studio 导出的 `CAM_*` MP4；
- 本机未安装 DJI Studio，无法现场导出；
- 因此以下问题未能用真实视频验证：
  1. 真实文件名是否符合 `CAM_YYYYMMDDHHMMSS_XXXX_X.*`（代码对该正则的解析已单测，但真实文件命名未验证）；
  2. 导出 MP4 的容器 `creation_time` 是否存在、与文件名是否一致；
  3. 相机时钟相对 Heygo 的实际偏移量（秒级，可能为 0 也可能几十秒）；
  4. 导出 MP4 的实际时长、帧率、分辨率、音轨情况（影响 concat 是否需要重编码回退）。

### 7.2 已为验证准备好的工具与步骤（Windows 侧 3 分钟完成）

```powershell
# ① 查看开拍时间 / 容器时长 / 容器 creation_time
python snowboard.py timestamp --source "D:\footage\CAM_20261215121850_0001_D.panorama.4K.mp4" --json

# ② 找一个锚点（摔倒、急停、起滑）在视频里的秒数 v 与 Heygo 对应时刻 h，反推时钟偏移
python snowboard.py timestamp --source "D:\footage\CAM_20261215121850_0001_D.panorama.4K.mp4" `
    --anchor-video-s <v> --anchor-heygo-time <h>

# ③ 生成清单并渲染（把 ② 得到的 offset 填进去）
python snowboard.py plan 2026-12-15 --run-index 7 --source "D:\footage\CAM_20261215121850_0001_D.panorama.4K.mp4" `
    --clock-offset <offset> --out out\manifest_r07.json
python snowboard.py render out\manifest_r07.json --out out\r07.mp4 --source-root "D:\footage"
```

无真实素材时，已用**合成 `CAM_*` 测试视频**（命名 `CAM_20261215121850_0001_D.test.mp4`，与第 7 趟开拍同刻）跑通端到端流程，结果见 `docs/TEST_REPORT.md`。

---

## 8. 技术选型结果

| 决策点 | 选型 | 理由 / 被否方案 |
|---|---|---|
| 时间同步 | 文件名 14 位时间 + 偏移公式 + 锚点反推 | 实测 dji-osv2mp4 的 `inject.py` 会写 `Keys:CreationDate` 回灌，违背「保留原始素材/不回灌」；且 osvcut 源码不写时间码。用剪辑清单保存映射更可控 |
| 时间轴唯一公式 | `video_s=(heygo_time-recording_start)+clock_offset` | 避免多处换算产生歧义；单测覆盖往返与夹取 |
| 原始 .OSV → MP4 | 外部 DJI Studio（默认）；osvcut 作为 M3+ 备选 | 当前不做全景拼接；osvcut 需 Windows+CUDA 且是研究原型，放第二阶段自动切片 |
| 选片规则 | 纯 Python 确定性规则（highlights / diagnosis） | 零 Token、可测试、可复现；不用 LLM 做选片 |
| 片段筛选粒度 | 分段（segment） | 接口最细粒度；无明细趟回退整趟 |
| HUD 实现 | ASS 字幕（libass `subtitles` 滤镜） | 零 Node/浏览器依赖、帧级确定；**否掉 Remotion**（重、需前端栈） |
| 渲染 | ffmpeg 子进程：`-ss/-t` 精确裁剪 → 拼接（`-c copy`，失败自动重编码） | 成熟、Windows 可用、命令纯函数可单测 |
| 数据层契约 | 剪辑清单 Manifest v1（JSON） | 数据层与渲染层解耦；不回写 MP4 元数据 |
| 归档格式 | 原样 JSON + `archive` 溯源 + `index.json` | 不裁剪字段，保证可追溯；不引入 SQLite（10 天/132 趟规模用 JSON 足够，避免过度设计） |
| 依赖策略 | 纯标准库 + 外部 ffmpeg | 零 pip 依赖，Windows 克隆即用；`pip install -e .` 仅为了获得命令名 |
| 测试框架 | `unittest` | 环境无 pytest，且标准库足够 |

---

## 9. 阻塞项

| # | 阻塞项 | 影响 | 解除条件 |
|---|---|---|---|
| B1 | 无真实 Osmo 360 视频（.OSV / DJI Studio 导出 MP4） | M0 第 6 项未实测；时钟偏移、真实文件名、容器时长未验证 | 用户在 Windows 上提供一段素材，跑 §7.2 |
| B2 | Windows 机器硬件/软件未实测 | M0 第 1/2 项只有脚本与 macOS 结果 | 用户运行 `python snowboard.py env-check` 并回贴 |
| B3 | 仅 6 趟有 `get_run` 明细 | 其他 11 趟只能整趟剪辑 | 需要时用 Heygo MCP 补归档（非代码阻塞） |
| B4 | 分段结束时间为推算值 | 段尾可能包含换刃过渡 | 接口限制，已在文档声明；如不满意可后续加尾部裁剪参数 |
| B5 | 原 DESIGN.md 缺失 | 文档依据来自本会话确认的架构 | 已重建为 v1.0；若另有原始版本请以原始版为准并告知差异 |

---

## 10. Windows 侧待办（按顺序）

1. `git pull` 拉取最新 `main`；确认 `python --version` ≥ 3.10、`ffmpeg -version` 可用。
2. `python snowboard.py env-check` → 把输出贴进本文 §2.2「Windows 实测」。
3. `python snowboard.py demo` → 确认本地产出 `out/demo/demo_highlights_2026-12-15_r07.mp4` 可播放、HUD 中文正常（若显示方框，用 `--font "思源黑体"` 指定字体）。
4. 有真实素材后按 §7.2 跑 `timestamp` → `plan` → `render`，把真实时钟偏移与成片反馈回来，进入 M3。
