#!/bin/sh
export CHROME_WRAPPER=/usr/lib/ungoogled-chromium/ungoogled-chromium
export CHROME_DESKTOP=ungoogled-chromium.desktop
set -f
exec "$CHROME_WRAPPER" --enable-gpu-rasterization $CHROME_FLAGS "$@"
