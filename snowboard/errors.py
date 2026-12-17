"""可预期错误类型。CLI 捕获后打印到 stderr 并以退出码 2 结束。"""

from __future__ import annotations


class SnowboardError(Exception):
    """所有可预期错误的基类。"""


class ConfigError(SnowboardError):
    """配置/预设错误。"""


class CatalogError(SnowboardError):
    """SQLite 目录、归档入库错误。"""


class ArchiveError(SnowboardError):
    """Heygo 原始归档缺失或格式错误。"""


class AssetError(SnowboardError):
    """素材索引错误。"""


class SyncError(SnowboardError):
    """时间同步/校准错误。"""


class EdlError(SnowboardError):
    """EDL 生成或校验错误。"""


class RenderError(SnowboardError):
    """渲染失败或校验失败。"""
