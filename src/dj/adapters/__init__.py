# -*- coding: utf-8 -*-
"""输入适配器：VirtualDJ / djay / 回放；每个软件独立解析，只写统一 Hub。"""

from .base import Adapter  # noqa: F401
from .djay import DjayAdapter  # noqa: F401

__all__ = ["Adapter", "DjayAdapter"]
