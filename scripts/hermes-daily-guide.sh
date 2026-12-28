#!/bin/bash
set -euo pipefail
exec python3 '/home/ubuntu/.hermes/scripts/hermes-daily-guide.py' "$@"
