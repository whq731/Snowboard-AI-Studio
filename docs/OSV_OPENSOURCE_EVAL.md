# 开源 OSV 直转工具实测评估（2026-12-17，Windows 11 + RTX 4060 Ti 8GB）

> 目标：验证不依赖 DJI Studio 的 OSV → 全景 / 竖屏 MP4 后台自动化路线，更新 DESIGN.md §9 技术选型。
> 测试素材：`media/original/CAM_20261217112904_0074_D.OSV`（Osmo 360 一代，2×3000×3000 鱼眼 HEVC 50fps，170.77s，带音频）。
> 测试环境：Python 3.13.14 + `.venv`；torch 2.11.0+cu128（CUDA 可用，RTX 4060 Ti 8GB）、av 19.1.0、numpy 2.5.5、opencv-python 5.1.0；FFmpeg 9.1（含 nvenc）。

---

## 1. 仓库核查

| 仓库 | 语言 / 许可 | 状态（2026-12-17 查询） | 结论 |
|---|---|---|---|
| `zindello/dji-osv-converter` | Python；**无 LICENSE 文件**（GitHub API license=None） | 85 文件，最后 push 2026-11-14，无 Release | 可本地测试；**集成/分发前必须取得作者授权** |
| `ezshrimps/osvcut` | Python；Apache-2.0 | 87 文件，最后 push 2026-12-05，研究原型，Windows+NVIDIA 实测过 | 可测试，许可清晰 |
| `Kemerd/OpenOSV` | C++20；Apache-2.0，46★ | Release 仅 Premiere / Resolve / VEGAS 插件 zip（无 CLI 预编译包）；`tools/osvtool` 有源码 | 本机缺 MSVC/CMake/CUDA Toolkit，**未实测** |
| `exodustw/dji-osv2mp4` | Python；MIT | 依赖 DJI Studio + SikuliX 模拟点击 | 不采用（回到 GUI 自动化，已弃路线） |

---

## 2. dji-osv-converter 实测

安装（`.venv`）：`pip install torch --index-url https://download.pytorch.org/whl/cu128` + `av numpy opencv-python` + `pip install -e out/research/dji-osv-converter --no-deps`。

### 2.1 发现的问题与本地补丁

直接跑 3000×3000 的 OSV 报错：

```
RuntimeError: shape '[1, 1, 3840, 3840]' is invalid for input of size 11520000
```

原因：该文件头里的校准块全是 3840×3840（8K 标定），而实际视频流是 3000×3000（非 8K 录制模式）；`pipeline.from_file` 取不到 3000 尺寸的校准块后回退到 3840 块，导致鱼眼尺寸与实际帧不符。

本地补丁（`out/research/dji-osv-converter/dji_osv_converter/pipeline.py`，4 行）：按实际流尺寸等比例缩放内参：

```python
size = _video_size(path)
calibs = read_osv_calibration(path, want_size=size)
for c in calibs:
    if (c.width, c.height) != size and c.width and c.height:
        sx, sy = size[0] / c.width, size[1] / c.height
        c.fx *= sx; c.fy *= sy; c.cx *= sx; c.cy *= sy
        c.width, c.height = size
```

补丁后输出画面几何正常（见 §2.3 抽帧），说明缩放假设成立。建议向上游提 issue/PR。

### 2.2 速度与规格（RTX 4060 Ti 8GB）

| 测试 | 输出 | 帧数 | 耗时 | 速度 | 产物 |
|---|---|---|---|---|---|
| 100 帧冒烟 | 3840×1920@50 | 100 | 25.9s（含 ~15s 启动/编译） | 3.9 fps（含启动） | 25.7MB |
| **30s 4K 全景** `--start 0 --count 1500 --levelling rocksteady_horizon` | 3840×1920@50 10-bit | 1500 | **138.8s** | **11.1 fps**（稳态约 11 fps） | **350.2MB（93 Mbps）**，HEVC Main10 yuv420p10le + AAC，时长 30.016s |
| 8K 冒烟 `--start 300 --count 150 --width 7680 --height 3840` | 7680×3840@50 10-bit | 150 | 45.2s | **3.4 fps** | 147.6MB/3s（约 394 Mbps）；推算 30s ≈ 7.4 分钟、~1.4GB；8GB 显存可跑，未 OOM |

- 输出自动带 360 球面标记（`spherical=True`）并保留原始 AAC 音频；10-bit 端到端。
- 默认码率很高（0.25 bpp：4K 约 93 Mbps），进我们 9:16 成片前建议 `--bitrate` 降到 25–40 Mbps 或直接用 4K。
- `--start/--count` 按帧定位，可直接只渲染候选片段（符合「只处理需要的 3 分钟」思路）。

### 2.3 画质目检（`out/osv_eval/`）

- `0074_30s_4k_rocksteady_horizon.mp4` 抽帧 `pano_1s.png` / `pano_10s.png` / `pano_20s.png` / `pano_29s.png`：接缝处（镜头交界）无明显重影/断线；雪山、缆车、太阳位置自然；地平线水平（rocksteady_horizon 生效）；天空渐变色带不明显。
- 8K 抽帧 `pano_8k.png`：细节正常。
- 局限：不做自拍杆消除（画面里人物/自拍杆按原始视角存在）；无 DJI Studio 官方导出样片，未做与官方的同帧量化对比（作者仓库自带对比数据：NCC 0.954 / SSIM 0.72 / PSNR 23.9dB vs DJI，未经我方复测）。

---

## 3. osvcut 实测

直接 `python osvcut.py spec.json`（同一 `.venv`，未装 scipy/numba，核心渲染不需要）：

```json
{
  "src": "F:/Snowboard-AI-Studio/media/original/CAM_20261217112904_0074_D.OSV",
  "in": 5.0, "out": 12.0,
  "proj": "flat", "size": [1080, 1920], "fps": 50,
  "seam": "flow", "stabilize": "level",
  "keys": [{"t": 0, "yaw": 0, "pitch": 0, "fov": 90}],
  "dst": "F:/Snowboard-AI-Studio/out/osv_eval/osvcut_0074_7s_9x16.mp4"
}
```

结果：

- **直接 OSV → 9:16 竖屏 MP4**：1080×1920@50，h264 yuv420p + AAC，7.000s，22MB；350 帧从启动到完成 <1 分钟（含 cuBLAS 初始化，日志仅一条无害 warning）。
- 抽帧 `osvcut_1s.png` / `osvcut_5s.png`：竖屏取景正确（雪道/山景/太阳/雪板头），水平校正生效，接缝干净；`yaw/pitch/fov` 可按 EDL 的 `view` 直接驱动。
- `in/out` 用秒数、从 OSV 文件起点计，与我们 `sync` 的时间轴（源视频秒）天然对齐；`--start`/`in` 支持任意片段局部渲染。
- 依赖：Python 3.10+、CUDA 版 PyTorch、ffmpeg/ffprobe（含 h264_nvenc/hevc_nvenc）在 PATH；许可 Apache-2.0。
- 定位：研究原型（作者自述），接口是 JSON spec，适合我们后台调用；未见官方导出对比，但同一作者仓库有接缝量化实验。

---

## 4. OpenOSV（未实测，原因）

- Release v0.6.5 只提供 `OpenOSV-0.6.5-{premiere,resolve,vegas}-windows-x64.zip` 三个 NLE 插件包；`osvtool` CLI（probe/extract/render/seam/spherical/lut/selfcheck）只有源码，需要 CMake + MSVC + CUDA Toolkit + FFmpeg 源码/vcpkg 构建。
- 本机检测：`cmake` / `nvcc` / `cl` / Visual Studio 均不存在，CUDA Toolkit 目录不存在 → 未编译、未测试。
- 若后续需要：装 VS Build Tools + CUDA Toolkit（约 8–10GB）后可按 `docs/BUILDING.md` 构建 `osvtool` 再对比；其主战场是 Premiere/Resolve 实时取景，后台无人值守优先级低于 dji-osv-converter / osvcut。

---

## 5. 选型结论（已同步进 DESIGN.md §9）

1. **DJI Studio 从强制依赖降为可选兜底/官方对照**，不再作为主链路。
2. **9:16 竖屏直出 → osvcut 为主**（Apache-2.0、秒级 in/out、yaw/pitch/fov 取景、IMU 水平校正、NVENC，正好对应 EDL 的 `view` 与 `source_in/out`）。
3. **360° 全景/备选 → dji-osv-converter**（4K 30s 2.3 分钟可接受；8K 约 7.4 分钟/30s；支持按帧局部渲染）。⚠️ 无 LICENSE，**先联系作者取得授权再集成**；未授权前只作为本机研究工具，不 vendor 进仓库。
4. **OpenOSV** 暂不投入构建，待需要 NLE 插件工作流或需要 CLI 对比时再评估。
5. 自拍杆/人物消除不属于上述工具能力，仍归 P1 视觉/取景（osvcut 的 nadir patch 可遮盖底部自拍杆，待验证）。

## 6. 下一步（接入 Snowboard AI Studio）

- 新增 `snowboard/panorama.py` 适配器（EDL → osvcut spec；`render` 增加 `--osv-source` 模式，直接把 OSV 片段渲染成 9:16 成片，再叠加 HUD/卡片/拼接）。
- 时间轴校验：用 osvcut `in/out` 与我们的 `source_in_s/source_out_s` 对齐；用 `--start/--count` 对 dji-osv-converter 做同样的帧级对齐验证。
- 真实雪日闭环：Heygo 12-17 数据归档后，直接 `select` 出 EDL → osvcut 逐段渲染 → HUD/卡片 → 成片；无需 DJI Studio。
