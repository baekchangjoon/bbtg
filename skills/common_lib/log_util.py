"""Minimal logging utility for standalone skills."""

import sys

def debug(msg: str):
    pass  # print(f"[DEBUG] {msg}", file=sys.stderr)

def warning(msg: str):
    print(f"[WARNING] {msg}", file=sys.stderr)

def info(msg: str):
    print(f"[INFO] {msg}", file=sys.stderr)
