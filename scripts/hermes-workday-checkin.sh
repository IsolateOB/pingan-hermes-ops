#!/bin/bash
set -euo pipefail
exec '/home/ubuntu/.hermes/bin/uv' run --offline --no-project \
  --python '/home/ubuntu/.hermes/tools/python-3.14.9+20261021-linux-x64/bin/python3' \
  python '/home/ubuntu/.hermes/scripts/hermes-workday-checkin.py' "$@"
