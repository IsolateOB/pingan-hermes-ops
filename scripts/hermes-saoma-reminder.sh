#!/bin/bash
set -euo pipefail
exec python3 '/home/ubuntu/.hermes/scripts/hermes-saoma-reminder.py' "$@"
