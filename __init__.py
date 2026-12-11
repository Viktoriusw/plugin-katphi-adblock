#!/usr/bin/env python3
"""Katphi AdBlock: bloqueador de anuncios y rastreadores para Katphi Browser."""

import os as _os
import sys as _sys

_d = _os.path.dirname(_os.path.abspath(__file__))
if _d not in _sys.path:
    _sys.path.insert(0, _d)

__version__ = "1.0.1"
__author__ = "Katphi Team"

from .plugin import (  # noqa: E402
    AdBlockPlugin,
    initialize_plugin,
    get_plugin_instance,
    shutdown_plugin,
)

__all__ = ["AdBlockPlugin", "initialize_plugin", "get_plugin_instance", "shutdown_plugin"]
