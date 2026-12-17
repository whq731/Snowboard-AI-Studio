# Windows 本地开发与运行指南

面向在 Windows 上拉取本仓库继续开发 / 运行的说明。所有命令在 PowerShell 中执行，假设仓库根目录为当前目录。

---

## 1. 一次性准备

### 1.1 必需

| 软件 | 检查命令 | 安装 |
|---|---|---|
| Python ≥ 3.10 | `python --version` | `winget install -e --id Python.Python.3.12`（或 3.11/3.13，安装时勾选 Add to PATH） |
| FFmpeg（含 libx264 + libass） | `ffmpeg -version` | `winget install -e --id Gyan.FFmpeg`（或从 gyan.dev 下 full build 解压后把 `bin` 加入 PATH） |
| Git | `git --version` | `winget install -e --id Git.Git` |

### 1.2 可选

| 软件 | 用途 | 安装 |
|---|---|---|
| ffprobe | 读取容器时长/creation_time（随 FFmpeg 一起安装） | 同上 |
| ExifTool | 查看/写入媒体元数据（本项目当前不写入） | `winget install -e --id exiftool.exiftool` |
| DJI Studio | 把原始 `.OSV` 导出为普通 MP4（模块 C） | DJI 官网下载安装 |
| Node.js | 仅未来接 osvcut 时需要，主链路不用 | `winget install -e --id OpenJS.NodeJS.LTS` |

### 1.3 拉取仓库并自检

```powershell
git clone https://github.com/whq731/Snowboard-AI-Studio.git
cd Snowboard-AI-Studio
python snowboard.py env-check
```

重点确认输出中：

- `[OK ] FFmpeg` 且 `libx264=True  subtitles(libass)=True`
- `-- Heygo 归档 --` 显示 `雪日 10 天 / 132 趟 / 明细 6 趟`

### 1.4 两种运行方式

- **零安装（推荐先这样）**：`python snowboard.py <子命令>`（自动把 `src\` 加入 `sys.path`）。
- **安装为命令（可选）**：
  ```powershell
  python -m pip install -e .
  snowboard-studio <子命令>
  ```
  等价于 `python -m snowboard_studio <子命令>`（需先把 `src` 加进 `PYTHONPATH` 或已安装）。

> 想用虚拟环境：`python -m venv .venv; .\.venv\Scripts\Activate.ps1`（`.venv/` 已在 `.gitignore`）。

---

## 2. 无真实素材先跑通：demo

```powershell
python snowboard.py demo
```

它会：

1. 用 ffmpeg 合成一段 170 秒测试视频 `out\demo\CAM_20261215121850_0001_D.test.mp4`（文件名时间 = 归档第 7 趟开拍时刻 2026-12-15 12:18:50 +08:00）；
2. 读取 `data\heygo\days\2026-12-15.json` 第 7 趟（IQ 117）及其明细分段；
3. 选片（默认 highlights：s02 → s01 → s03）、生成 `out\demo\demo_manifest_2026-12-15_r07.json`；
4. 裁剪 + 烧录 ASS HUD + 拼接，输出 `out\demo\demo_highlights_2026-12-15_r07.mp4`。

常用变体：

```powershell
python snowboard.py demo --mode diagnosis --max-clips 2        # 技术复盘模式
python snowboard.py demo --max-clips 1 --font "Microsoft YaHei"
python snowboard.py demo --no-hud
```

如果 HUD 中文显示为方块，用 `--font "思源黑体 CN"` 之类指定系统已安装的中文字体。

---

## 3. 真实素材流程（原始 .OSV → 成片）

### 3.1 先把 .OSV 导出为 MP4

用 DJI Studio 打开原始 `.OSV`，导出为普通 MP4（保留原始文件名前缀 `CAM_YYYYMMDDHHMMSS_XXXX_D.*` 最方便）。
项目不修改原始 `.OSV`，也不回写导出 MP4 的元数据。

建议目录约定：

```
D:\snowboard\
├─ osv\       原始 .OSV（只读，不参与 git）
└─ footage\   DJI Studio 导出的 MP4
   └─ CAM_20261215121850_0001_D.panorama.4K.mp4
```

### 3.2 确认开拍时间与容器信息

```powershell
python snowboard.py timestamp --source "D:\snowboard\footage\CAM_20261215121850_0001_D.panorama.4K.mp4"
```

输出会给出：

- `recording_start`：从文件名解析的 `2026-12-15T12:18:50+08:00`（若文件名不是 `CAM_` 规范，用 `--recording-start "2026-12-15T12:18:50+08:00"` 手动指定）
- `container_duration_s`：ffprobe 或 `ffmpeg -i` 探测的时长
- `container_creation_time`（若有）

### 3.3 校准相机时钟偏移（有偏差时才需要）

在视频里找一个能对应到 Heygo 时间轴的动作（摔倒 / 急停 / 起滑），记录它在视频里出现的秒数 `v`，以及 Heygo 里该动作的时刻 `h`：

```powershell
python snowboard.py timestamp --source "D:\...\CAM_...mp4" `
    --anchor-video-s 32 --anchor-heygo-time 2026-12-15T12:18:57+08:00
# 输出 computed_clock_offset_s: 25.0  → 相机时钟比 Heygo 快 25 秒
```

也可以把 `--anchor-video-s` / `--anchor-heygo-time` 直接传给 `plan`（等价于传 `--clock-offset`，但不用自己算）。

### 3.4 选片 → 清单

```powershell
python snowboard.py day 2026-12-15                       # 先看第几趟值得剪
python snowboard.py plan 2026-12-15 --run-index 7 `
    --source "D:\snowboard\footage\CAM_20261215121850_0001_D.panorama.4K.mp4" `
    --clock-offset 0 --max-clips 3 --mode highlights `
    --out out\manifest_2026-12-15_r07.json
```

- `--mode diagnosis`：挑带诊断的分段（可按 `--issue-id` 过滤），用于技术复盘
- `--min-iq` / `--min-duration` / `--max-clips` / `--sort iq_desc|chronological` 调选片
- 该趟若没有归档 `get_run` 明细，会自动整趟回退（清单里 `level="run"`，`warnings` 有说明）
- 清单里的 `source` 只保存文件名；`--source` 只用于解析开拍时刻与探测时长

### 3.5 渲染成片

```powershell
# 先看命令（不执行）：
python snowboard.py render out\manifest_2026-12-15_r07.json --out out\r07.mp4 --dry-run

# 实际渲染：
python snowboard.py render out\manifest_2026-12-15_r07.json --out out\r07.mp4 `
    --source-root "D:\snowboard\footage"
```

- 清单与视频同目录时可省略 `--source-root`（素材解析顺序：绝对路径 → `--source-root` → 清单所在目录 → 清单 `source.path` 所在目录 → 当前目录）
- `--no-hud` 不烧录 HUD；`--font "微软雅黑"` 指定字体；`--crf 18 --preset medium` 改画质；`--workdir out\work --keep-temp` 保留中间片段与 ASS 便于排查
- 音频：源有音轨则保留并转 AAC；源无音轨（`-map 0:a?`）也能正常渲染

---

## 4. 运行测试

```powershell
python -m unittest discover -s tests -p "test_*.py"
python -m unittest discover -s tests -p "test_*.py" -v        # 看每条用例
python -m unittest discover -s tests -p "test_timeline.py" -v # 只跑某个模块
```

- 96 条用例，纯标准库；端到端渲染用例（`tests\test_e2e_render.py`，4 条）在无 ffmpeg / 无 subtitles 滤镜时自动跳过。
- 测试会临时合成小视频并在系统临时目录里渲染，不污染仓库。

---

## 5. 继续开发：模块在哪

| 想改什么 | 改哪个文件 | 注意 |
|---|---|---|
| 时间轴公式 / 文件名解析 | `src\snowboard_studio\timeline.py` | 公式全项目唯一定义，勿在别处重复实现 |
| 分段起止推算 | `heygo_archive.py` → `segment_spans()` | 接口不返回结束时间 |
| 选片规则 / 打分 | `selector.py` → `score_for()` / `select()` | 分数必须由模式决定，保持确定性 |
| 清单字段 | `manifest.py` + `DESIGN.md §4.3` | 先改文档再改代码；`validate_manifest` 同步更新 |
| HUD 文案 / 样式 | `hud.py` | 只能展示真实字段，缺失即跳过 |
| ffmpeg 参数 | `ffmpeg_cmd.py`（纯函数，先写测试） | 字幕滤镜只传文件名（cwd=临时目录） |
| 渲染流程 | `render.py` | 流复制失败自动重编码 |
| 新子命令 | `cli.py` + `build_parser()` | 测试写在 `tests\test_cli.py` |

改完跑一遍：

```powershell
python -m unittest discover -s tests -p "test_*.py"
python snowboard.py demo
```

---

## 6. 常见问题

| 现象 | 原因 / 解决 |
|---|---|
| `错误：找不到 ffmpeg（'ffmpeg'）` | 没装或没进 PATH；装完重开终端，或 `--ffmpeg "C:\ffmpeg\bin\ffmpeg.exe"` |
| `ffmpeg 失败：No such filter: 'subtitles'` | 装的 ffmpeg 不带 libass；换 gyan.dev full build / Gyan.FFmpeg |
| HUD 中文显示成方块 | 字体缺失；`--font "思源黑体 CN"` 或 `--font "SimHei"` |
| `无法从文件名解析拍摄时间` | 文件名不是 `CAM_YYYYMMDDHHMMSS_XXXX_X.*`；用 `--recording-start ISO8601` |
| 片段整体错位几秒~几十秒 | 相机时钟偏移；按 §3.3 校准后传 `--clock-offset` |
| `分段起点 xx s 超出视频时长` / 没有满足条件的片段 | 素材比该趟短，或视频对应的不是这一趟；检查 `plan` 打印的 `recording_start` 与素材时长 |
| `plan` 没选到片段 | 默认 `min_iq=100`、`min_duration=20`；放宽 `--min-iq` / `--min-duration`，或该趟无明细时用整趟回退 |
| PowerShell 里中文乱码 | 先执行 `chcp 65001` 或 `$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new()` |
| 渲染输出没有声音 | 源素材本身无音轨（`-map 0:a?` 允许无音轨） |
| concat 报错 | 已自动回退重编码；若仍失败，看 `--workdir` 保留的中间文件，用 `--keep-temp` 保留并检查 `concat.txt` |
| `pip install -e .` 很慢/失败（无网络） | 用零安装入口 `python snowboard.py ...`，无需 pip |
