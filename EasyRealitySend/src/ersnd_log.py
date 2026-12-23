# -*- coding: utf-8 -*-
"""ERSND 运行日志：%LOCALAPPDATA%\\EasyReality\\ERSND\\logs\\ersnd.log"""

import logging
from diagnostic_privacy import DiagnosticFormatter
import os
from logging.handlers import RotatingFileHandler

from dj_config import config_dir


def log_dir():
    return os.path.join(config_dir(), "logs")


def log_path():
    return os.path.join(log_dir(), "ersnd.log")


def _setup():
    path = log_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        logger = logging.getLogger("ersnd")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        if not logger.handlers:
            h = RotatingFileHandler(path, maxBytes=1_000_000,
                                    backupCount=3, encoding="utf-8")
            h.setFormatter(DiagnosticFormatter(
                "%(asctime)s %(levelname)s %(message)s"))
            logger.addHandler(h)
        return logger
    except Exception:                                            # noqa: BLE001
        return logging.getLogger("ersnd")


log = _setup()
