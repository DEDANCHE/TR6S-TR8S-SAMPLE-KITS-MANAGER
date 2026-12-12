"""TR-6S & TR-8S Sample & Kits Manager.

Cross-platform application and library (macOS, Windows, Linux) to create,
inspect, convert, manage, and transfer .t6k (Roland TR-6S) and .t8k (Roland TR-8S)
sample kit files via SD card and USB MIDI SysEx.
"""

import os

__version__ = os.environ.get("TR_MANAGER_VERSION", "0.2.0").strip() or "0.2.0"
__author__ = "DEDANCHE"
