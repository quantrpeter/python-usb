"""CLI entry point for python-usb."""

from __future__ import annotations

import argparse
import json
import sys
from typing import List

from . import __version__
from .device import USBDevice
from .discover import discover
from .tree import render_tree


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python-usb",
        description="List USB devices in a developer-friendly tree view.",
    )
    parser.add_argument(
        "-V", "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    parser.add_argument(
        "-j", "--json",
        action="store_true",
        help="output as JSON instead of tree view",
    )
    parser.parse_args(argv)

    try:
        devices = discover()
    except RuntimeError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

    args = parser.parse_args(argv)
    if args.json:
        print(json.dumps(_devices_to_dicts(devices), indent=2))
    else:
        render_tree(devices)


def _devices_to_dicts(devices: List[USBDevice]) -> list:
    return [_dev_dict(d) for d in devices]


def _dev_dict(dev: USBDevice) -> dict:
    d: dict = {"name": dev.name}
    for attr in (
        "vendor_id", "product_id", "vendor_name", "product_name",
        "serial", "speed", "bus", "address", "device_class",
        "driver", "max_power", "version", "port",
    ):
        val = getattr(dev, attr)
        if val is not None:
            d[attr] = val
    if dev.children:
        d["children"] = _devices_to_dicts(dev.children)
    return d
