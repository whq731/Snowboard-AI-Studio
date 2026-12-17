# Snowboard-AI-Studio

Heygo 滑行数据（分段级）× DJI Osmo 360 视频 → 自动选片 → HUD 成片。
**全本地、确定性、零大模型 Token**：Python 标准库 + ffmpeg，无第三方运行时依赖。

- 交接文档（接手先读）：[HANDOFF.md](HANDOFF.md)
- 设计文档（当前基线 v1.0）：[DESIGN.md](DESIGN.md)
- **v1.0 进展报告（M0→M1→M2 实测 / 阻塞项 / 下一步）**：[docs/V1_PROGRESS.md](docs/V1_PROGRESS.md)
- **开源 OSV 直转工具实测（dji-osv-converter / osvcut / OpenOSV）**：[docs/OSV_OPENSOURCE_EVAL.md](docs/OSV_OPENSOURCE_EVAL.md)
- M0 报告（旧版实现的环境记录）：[docs/M0_REPORT.md](docs/M0_REPORT.md)
- Windows 运行指南：[docs/WINDOWS_GUIDE.md](docs/WINDOWS_GUIDE.md)
- 旧版测试与端到端 demo 结果：[docs/TEST_REPORT.md](docs/TEST_REPORT.md)

---

## v1.0 快速开始（`python -m snowboard`，DESIGN.md 基线）

> 2026-12-17 起 `DESIGN.md` v1.0 是唯一设计基线，新代码在根目录 `snowboard/` 包（SQLite 目录 + 素材索引 + 时间校准 + 竖屏 EDL v1 + 1080×1920 成片）。旧 `snowboard.py` / `src/snowboard_studio/` 保留可运行（150 条单测中含旧版 96 条）。

依赖：Python ≥ 3.10、ffmpeg/ffprobe（libx264 + libass）、ExifTool（推荐，缺了会降级）。`.OSV` 直出竖屏成片走开源 osvcut（`out/research/osvcut`，Apache-2.0，需仓库 `.venv`：torch CUDA、opencv、ultralytics），**不再依赖 DJI Studio**（仅作可选对照/兜底）。自动取景权重 `models/yolo11n.pt` 缺失时会自动下载（GitHub）。

```powershell
# 1) Heygo 归档入库（离线 JSON；data/raw/heygo 已有 10 天 132 趟，旧 data/heygo 会自动原样迁移）
python -m snowboard ingest --heygo-json data/raw/heygo --heygo-only

# 2) 素材入库 + 自动索引（OSV / 已导出 MP4 / LRF；只读，不改原文件）
python -m snowboard ingest --media "D:\footage"

# 3) 人工锚点校准相机时差并查看分段映射（VIDEO_S@Heygo ISO 时间）
python -m snowboard sync --date 2026-12-15 --anchor "137@2026-12-15T12:20:49+08:00" --save

# 4) 生成 30s 竖屏 EDL（tiktok_15s / tiktok_30s / tiktok_60s）
python -m snowboard select --date 2026-12-15 --preset tiktok_30s --run-index 7
#   · OSV 素材默认自动取景：YOLO 检测离相机最近的骑手 → 每 0.5s 一个关键帧把人物放到画面
#     (0.55, 0.53) 接近居中、fov=125 缩放保留雪道环境（给左上紧凑 HUD 留位），EDL 写入 view.keys；
#     可用 --view "yaw,pitch,fov" 强制静态取景，--no-auto-frame 关闭跟踪（回退 default_view）
#   · 雪日集锦（跨趟）：加 --all-runs（每个入选项取覆盖最长的素材）
#   · 先出关键帧确认（不渲染整片）：render 前用 frames 抽静帧 + 叠 HUD + 拼图
python -m snowboard frames --project 2026-12-17-day-tiktok_30s
python -m snowboard frames --project 2026-12-17-day-tiktok_30s --times 1.5,5,8.5
#     输出 output/<date>/frames/<project>/<clip>_f<秒>s.png + sheet.png + frames.json

# 5) 预览 / dry-run ffmpeg 命令 / 渲染成片（输出 output/<date>/<project>.mp4）
python -m snowboard preview --project 2026-12-15-r07-tiktok_30s --commands
python -m snowboard render --project 2026-12-15-r07-tiktok_30s --offline
#   可选：--bookends 片头卡+片尾雪日数据卡；重复运行自动复用缓存（--force 强制重渲染）

# 6) 人工修剪 / 确认：改入出点、倍速、顺序；review_status 记录 adjusted/confirmed
python -m snowboard adjust --project 2026-12-15-r07-tiktok_30s --clip 2026-12-15-r07-s03 --source-in 140 --source-out 146
python -m snowboard confirm --project 2026-12-15-r07-tiktok_30s
#   改了源区间且该段是自动跟踪取景时，adjust 会按新区间重算骑手关键帧（失败保留旧 keys 并裁剪越界帧）
#   其它 preset：tiktok_15s / tiktok_30s / tiktok_30s_top2（只取评分前 2 段各 15s）/ tiktok_60s / review_90s（技术复盘 90s，chronological）
#   select --slowmo 0.6 可整片慢放（0.5–2.0 倍速）

# 7) 雪日复盘：离线模板报告（Markdown+JSON）+ 1080×1920 海报 PNG（需要 Pillow）
python -m snowboard recap --date 2026-12-15 --offline --photo "D:\photo.jpg"

# 无真实素材时：用明确标记的合成竖屏测试视频跑通 M2/M3 全流程（out/demo_v1/，含成片/海报/报告）
python -m snowboard demo
python -m snowboard demo --bookends
```

- 配置在 `configs/presets.json`（时区、竖屏预设、评分权重、渲染/HUD 默认、`framing` 自动取景参数、`default_view` 静态取景）。测试：`python -m unittest discover -s tests -p "test_*.py"`。
- `recap` 海报只允许替换照片区，其余版式/文字/数据不变；训练重点为本地模板建议，非模型判断。
- 真实素材已验证：2026-12-17 雪日（15 趟 Heygo + 3 段真实 OSV）闭环出片，见 [docs/V1_PROGRESS.md](docs/V1_PROGRESS.md) §9/§10。

---

## 旧版快速开始（`python snowboard.py`，参考实现，仍可运行）

要求：Python ≥ 3.10、ffmpeg（需带 libx264 与 subtitles/libass 滤镜；Windows 用 `winget install Gyan.FFmpeg` 即可）。
不需要 `pip install`，克隆后直接跑：

```powershell
# 1) 环境检查（CPU/GPU/显存/内存/磁盘 + 工具 + 归档状态）
python snowboard.py env-check

# 2) 看看归档了什么
python snowboard.py days
python snowboard.py day 2026-12-15

# 3) 无真实素材也能跑通：合成测试视频 → 选片 → HUD → 成片（输出在 out/demo/）
python snowboard.py demo
```

安装为命令（可选）：

```powershell
pip install -e .
snowboard-studio demo
```

## 用真实素材的流程

```powershell
# ① 确认视频开拍时间（从 DJI 文件名 CAM_YYYYMMDDHHMMSS_* 解析）
python snowboard.py timestamp --source "D:\footage\CAM_20261215121850_0001_D.panorama.4K.mp4"

# ② 如有相机时钟偏差：找一个人工锚点（摔倒/急停/起滑）反推 offset
python snowboard.py timestamp --source "D:\footage\CAM_...mp4" `
    --anchor-video-s 32 --anchor-heygo-time 2026-12-15T12:18:57+08:00

# ③ 选片生成剪辑清单（第 7 趟，highlights 模式，最多 3 段）
python snowboard.py plan 2026-12-15 --run-index 7 `
    --source "D:\footage\CAM_...mp4" --max-clips 3 --clock-offset 0 `
    --out out\manifest_2026-12-15_r07.json

# ④ 按清单渲染成片（--source-root 可选，清单与视频不同目录时指定）
python snowboard.py render out\manifest_2026-12-15_r07.json `
    --out out\2026-12-15_r07.mp4 --source-root "D:\footage"
```

也可以先看将执行的 ffmpeg 命令（不执行）：

```powershell
python snowboard.py render out\manifest_...json --out out\x.mp4 --dry-run
```

## 子命令

| 命令 | 作用 |
|---|---|
| `env-check` | 本机环境检查（`--json` 输出机器可读） |
| `days` / `day DATE` | 列出归档雪日 / 查看某天每趟指标（`--json`） |
| `archive-index` | 重新生成 `data/heygo/index.json` |
| `timestamp --source F` | 打印开拍时刻、容器时长；带 `--anchor-*` 反推相机时钟偏移 |
| `plan DATE --run-index N --source F` | 选片并生成 `manifest.json`（`--mode highlights|diagnosis`、`--min-iq`、`--min-duration`、`--max-clips`、`--issue-id`、`--sort`、`--clock-offset`、`--anchor-*`、`--duration`） |
| `validate MANIFEST` | 校验清单文件 |
| `render MANIFEST --out OUT.mp4` | 裁剪 + ASS HUD 烧录 + 拼接（`--dry-run`、`--no-hud`、`--font`、`--source-root`、`--crf`、`--preset`、`--workdir`、`--keep-temp`） |
| `demo` | 用合成 `CAM_*` 测试视频跑通端到端（`--max-clips`、`--mode diagnosis` 等） |

退出码：`0` 成功，`2` 可预期错误（原因打印到 stderr）。

## 数据与归档

`data/heygo/` 是 Heygo MCP `get_day` / `get_run` 的**原样归档**（仅加 `archive` 溯源字段）：

- `days/<date>.json`：10 个雪日 132 趟（2026-11-29 ~ 2026-12-15）
- `days/<date>/runs/<run_id>.json`：6 趟完整 `get_run` 明细（2026-12-15 第 7/10/12/15/16/17 趟）
- 归档根目录可用 `--archive-root` 或环境变量 `SNOWBOARD_ARCHIVE` 覆盖

> 运行时不调用网络/MCP。补归档请用 Heygo MCP 取回原始 JSON 后按上述路径存放。

## 能力边界（重要）

Heygo 只提供**分段级**数据（实测：只有 `get_day` / `get_run` 两个工具，无单弯数组、无时序数组，分段结束时间不返回）。因此：

- ✅ 可以做：按分段选片、分段指标 HUD（IQ、四维、立刃峰值、速度峰值、弯数、节奏、诊断/亮点文案）
- ❌ 不能做：单弯级剪辑（L2）、实时立刃/速度曲线（L3）、3D 轨迹回放
- 分段结束时间由 `下一段开始`（末段用 `趟开始 + 时长`）推算；HUD 只显示真实字段，缺失即跳过，**不编造数据**

## 项目结构

```
snowboard.py              零安装入口
src/snowboard_studio/     核心包（models / timeline / heygo_archive / selector / manifest / hud / ffmpeg_cmd / render / envcheck / demo / cli）
data/heygo/               Heygo 归档
scripts/check_env.py      环境检查脚本（不安装也能跑）
tests/                    单元测试（unittest，96 条）
docs/                     M0 报告、Windows 指南、测试报告
```

## 测试

```powershell
python -m unittest discover -s tests -p "test_*.py"
```

纯 Python 测试不依赖 ffmpeg；端到端渲染测试在缺少 ffmpeg 时自动跳过。

## 开发原则

1. Windows 本地优先（路径、字体、ffmpeg 调用都按 Windows 兼容处理）
2. 确定性程序与本地计算优先，降低大模型 Token 消耗（当前为 0）
3. 复用成熟开源工具（ffmpeg；可选 DJI Studio / exiftool / osvcut）
4. 保留原始滑行数据与视频素材，**不修改原文件、不回灌元数据**
5. 禁止虚构 Heygo 接口、实时运动数据及技术评分
6. 模块独立、可替换、可测试；先跑通完整的最小版本，不过度设计
