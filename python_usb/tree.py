"""Render USB device tree to the terminal."""

from __future__ import annotations

import sys
from typing import List, TextIO

from .device import USBDevice

# ANSI color helpers — disabled when output is not a tty.
_USE_COLOR = hasattr(sys.stdout, "isatty") and sys.stdout.isatty()

_RESET = "\033[0m" if _USE_COLOR else ""
_BOLD = "\033[1m" if _USE_COLOR else ""
_DIM = "\033[2m" if _USE_COLOR else ""
_CYAN = "\033[36m" if _USE_COLOR else ""
_YELLOW = "\033[33m" if _USE_COLOR else ""
_GREEN = "\033[32m" if _USE_COLOR else ""
_MAGENTA = "\033[35m" if _USE_COLOR else ""
_WHITE = "\033[97m" if _USE_COLOR else ""

_PIPE = "│   "
_TEE = "├── "
_LAST = "└── "
_BLANK = "    "


def render_tree(devices: List[USBDevice], file: TextIO = sys.stdout) -> None:
    if not devices:
        print("No USB devices found.", file=file)
        return
    for i, dev in enumerate(devices):
        _render_node(dev, "", i == len(devices) - 1, file)


def _render_node(dev: USBDevice, prefix: str, is_last: bool, file: TextIO) -> None:
    connector = _LAST if is_last else _TEE

    title = f"{_BOLD}{_WHITE}{dev.name}{_RESET}"
    id_str = ""
    if dev.id_pair:
        id_str = f" {_CYAN}[{dev.id_pair}]{_RESET}"
    print(f"{prefix}{connector}{title}{id_str}", file=file)

    child_prefix = prefix + (_BLANK if is_last else _PIPE)

    details = _detail_lines(dev)
    for line in details:
        print(f"{child_prefix}{_DIM}{line}{_RESET}", file=file)

    for i, child in enumerate(dev.children):
        _render_node(child, child_prefix, i == len(dev.children) - 1, file)


def _detail_lines(dev: USBDevice) -> List[str]:
    lines: List[str] = []

    if dev.vendor_name:
        lines.append(f"Vendor:    {dev.vendor_name}")
    if dev.serial:
        lines.append(f"Serial:    {dev.serial}")
    if dev.speed:
        lines.append(f"Speed:     {dev.speed}")
    if dev.device_class:
        lines.append(f"Class:     {dev.device_class}")
    if dev.driver:
        lines.append(f"Driver:    {dev.driver}")
    if dev.bus or dev.address:
        loc_parts = []
        if dev.bus:
            loc_parts.append(f"Bus {dev.bus}")
        if dev.address:
            loc_parts.append(f"Dev {dev.address}")
        lines.append(f"Location:  {', '.join(loc_parts)}")
    if dev.max_power:
        lines.append(f"Power:     {dev.max_power}")
    if dev.version:
        lines.append(f"USB Ver:   {dev.version}")

    return lines
