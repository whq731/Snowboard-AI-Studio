"""Snowboard AI Studio——确定性滑雪视频剪辑管线（L1 分段级）。

模块划分（相互独立、可替换、可测试）：
    models         数据模型、异常类型与时间工具
    heygo_archive  Heygo MCP 归档数据的读取与查询（只读本地，零 Token）
    timeline       OSV / MP4 拍摄时间解析、Heygo 时间轴映射与时钟校准
    selector       分段级选片规则（确定性，无模型调用）
    manifest       剪辑清单（Edit Manifest）生成与校验
    hud            ASS 字幕形式的 HUD 叠加层生成
    ffmpeg_cmd     ffmpeg 命令构建（纯函数，便于单测）
    render         渲染执行（剪辑 + HUD + 拼接）
    envcheck       本机环境检查（硬件 / 工具 / 归档）
    demo           合成测试素材 + 端到端 demo
    cli            命令行入口
"""

__version__ = "0.1.0"
