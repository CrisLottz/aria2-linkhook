#!/bin/sh
exec python3 "$(dirname "$0")/hook.py" error "$1"
