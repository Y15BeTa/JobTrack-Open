"""配置读取——从 yaml 文件加载，代码不硬编码任何个人偏好。

加载顺序：优先读取 config.local.yaml（私有，gitignore），
读不到则回退 config.example.yaml（开源模板）。
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PORT = 18728
CONFIG_FILES = [
    ROOT / "config.local.yaml",   # 私有配置（gitignore），优先
    ROOT / "config.example.yaml",  # 开源模板，兜底
]


@lru_cache(maxsize=1)
def load_config() -> dict:
    """加载配置（带缓存，进程内只读一次）。"""
    override = os.environ.get("JOBTRACK_CONFIG")
    for path in [Path(override)] if override else CONFIG_FILES:
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                return yaml.safe_load(f)
    raise FileNotFoundError("找不到 config.local.yaml 或 config.example.yaml")


def get(*keys, default=None):
    """按路径取配置值，如 get('app', 'port') -> 18728。"""
    data = load_config()
    current = data
    for key in keys:
        if not isinstance(current, dict) or key not in current:
            return default
        current = current[key]
    return current


def local_port():
    """本机端口：JOBTRACK_PORT 环境变量 > 配置 app.port > 18728。"""
    raw = os.environ.get("JOBTRACK_PORT", "").strip() or get("app", "port", default=DEFAULT_PORT)
    try:
        port = int(raw)
    except (TypeError, ValueError):
        raise ValueError(f"端口必须是整数：{raw!r}") from None
    if not 1 <= port <= 65535:
        raise ValueError(f"端口必须在 1-65535 之间：{port}")
    return port
