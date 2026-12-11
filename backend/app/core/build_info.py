"""Build-time license constants.

The release builder injects a frozen runtime hook which changes BUILD_FLAVOR to
``release`` before the application starts.  Source execution deliberately uses
the conservative development default below; no runtime configuration file or
environment variable can turn a release build into a development build.
"""
from __future__ import annotations

BUILD_FLAVOR = "development"
PRODUCT_ID = "local-highlight-studio"
LICENSE_FORMAT_VERSION = 1
LICENSE_KEY_ID = "ed25519-2026-01"
APP_VERSION = "1.1.10"
