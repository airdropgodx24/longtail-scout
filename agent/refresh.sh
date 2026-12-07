#!/usr/bin/env bash
# Longtail Scout refresh: rescan the long tail and rebuild the dashboard.
# Safe to run on a schedule (e.g. every 6 hours). Calibration is slow and
# only needs a daily run, so it is not part of the refresh.
set -euo pipefail
cd "$(dirname "$0")/.."
python3 agent/scout.py
python3 agent/build_site.py
echo "Refresh done. Publish docs/ to GitHub Pages to go live."
