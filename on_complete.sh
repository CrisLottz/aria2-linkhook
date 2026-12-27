#!/bin/sh
exec python3 "$(dirname "$0")/hook.py" complete "$1"
