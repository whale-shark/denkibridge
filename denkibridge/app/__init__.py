"""DenkiBridge application package."""

import os

_DEFAULT_VERSION = "1.0.0"
__version__ = os.environ.get("APP_VERSION", "").strip() or _DEFAULT_VERSION
