"""Cross-platform USB device discovery."""

from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
import platform
import re
import subprocess
from pathlib import Path
from typing import List, Optional

from .device import USBDevice

_USB_CLASSES = {
    "00": "Per-interface",
    "01": "Audio",
    "02": "CDC-Comm",
    "03": "HID",
    "05": "Physical",
    "06": "Image",
    "07": "Printer",
    "08": "Mass Storage",
    "09": "Hub",
    "0a": "CDC-Data",
    "0b": "Smart Card",
    "0d": "Content Security",
    "0e": "Video",
    "0f": "Personal Healthcare",
    "10": "Audio/Video",
    "11": "Billboard",
    "12": "USB-C Bridge",
    "dc": "Diagnostic",
    "e0": "Wireless",
    "ef": "Miscellaneous",
    "fe": "Application Specific",
    "ff": "Vendor Specific",
}

_IOREG_DEVICE_CLASSES = {"IOUSBHostDevice", "IOUSBDevice"}
_IOREG_NODE_RE = re.compile(
    r"^(?P<prefix>(?:\| |\s{2})*)\+-o (?P<name>.+?)  <class (?P<class_name>[^,>]+)"
)
_IOREG_PROPERTY_RE = re.compile(r'"(?P<key>[^"]+)"\s*=\s*(?P<value>.+)$')


@dataclass
class _MacOSIONode:
    name: str
    class_name: str
    properties: dict[str, object] = field(default_factory=dict)
    children: list[_MacOSIONode] = field(default_factory=list)


def discover() -> List[USBDevice]:
    """Return USB device tree for the current platform."""
    system = platform.system()
    if system == "Darwin":
        return _discover_macos()
    elif system == "Linux":
        return _discover_linux()
    elif system == "Windows":
        return _discover_windows()
    else:
        raise RuntimeError(f"Unsupported platform: {system}")


# ---------------------------------------------------------------------------
# macOS
# ---------------------------------------------------------------------------

def _discover_macos() -> List[USBDevice]:
    devices = _discover_macos_system_profiler()
    if devices:
        return devices
    return _discover_macos_ioreg()


def _discover_macos_system_profiler() -> List[USBDevice]:
    try:
        raw = subprocess.check_output(
            ["system_profiler", "SPUSBDataType", "-json"],
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
    except (subprocess.SubprocessError, FileNotFoundError):
        return []
    data = json.loads(raw)
    items = data.get("SPUSBDataType", [])
    return [dev for item in items for dev in _parse_macos_item(item)]


def _discover_macos_ioreg() -> List[USBDevice]:
    try:
        raw = subprocess.check_output(
            ["ioreg", "-p", "IOUSB", "-w0", "-l"],
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
    except (subprocess.SubprocessError, FileNotFoundError):
        return []
    return _parse_macos_ioreg(raw.decode(errors="replace").splitlines())


def _parse_macos_item(item: dict) -> List[USBDevice]:
    devices: List[USBDevice] = []
    if "_items" in item:
        for child in item["_items"]:
            devices.extend(_parse_macos_entry(child))
    else:
        devices.extend(_parse_macos_entry(item))
    return devices


def _parse_macos_entry(entry: dict) -> List[USBDevice]:
    vid_pid = entry.get("vendor_id", ""), entry.get("product_id", "")

    vid_raw = entry.get("vendor_id", "") or ""
    pid_raw = entry.get("product_id", "") or ""
    vid = _extract_hex(vid_raw)
    pid = _extract_hex(pid_raw)

    speed_raw = entry.get("device_speed", "")
    speed = _normalise_speed(speed_raw)

    dev = USBDevice(
        name=entry.get("_name", "Unknown"),
        vendor_id=vid,
        product_id=pid,
        vendor_name=entry.get("manufacturer", None),
        serial=entry.get("serial_num", None),
        speed=speed,
        bus=entry.get("location_id", "").split("/")[0] if entry.get("location_id") else None,
        max_power=entry.get("bus_power_used", entry.get("bus_power", None)),
        device_class=None,
    )
    if "_items" in entry:
        for child in entry["_items"]:
            dev.children.extend(_parse_macos_entry(child))
    return [dev]


def _parse_macos_ioreg(lines: List[str]) -> List[USBDevice]:
    roots: list[_MacOSIONode] = []
    stack: list[_MacOSIONode] = []
    current_node: Optional[_MacOSIONode] = None
    in_properties = False

    for line in lines:
        node_match = _IOREG_NODE_RE.match(line)
        if node_match:
            depth = len(node_match.group("prefix")) // 2
            node = _MacOSIONode(
                name=_strip_ioreg_location(node_match.group("name").strip()),
                class_name=node_match.group("class_name"),
            )
            stack = stack[:depth]
            if stack:
                stack[-1].children.append(node)
            else:
                roots.append(node)
            stack.append(node)
            current_node = node
            in_properties = False
            continue

        if current_node is None:
            continue

        stripped = line.strip()
        block_marker = stripped.replace("|", "").strip()
        if block_marker == "{":
            in_properties = True
            continue
        if block_marker == "}":
            in_properties = False
            continue
        if not in_properties:
            continue

        property_match = _IOREG_PROPERTY_RE.search(line)
        if property_match:
            current_node.properties[property_match.group("key")] = _parse_ioreg_value(
                property_match.group("value")
            )

    return _macos_ioreg_nodes_to_devices(roots)


def _macos_ioreg_nodes_to_devices(nodes: List[_MacOSIONode]) -> List[USBDevice]:
    devices: List[USBDevice] = []
    for node in nodes:
        child_devices = _macos_ioreg_nodes_to_devices(node.children)
        if node.class_name not in _IOREG_DEVICE_CLASSES:
            devices.extend(child_devices)
            continue
        devices.append(_macos_ioreg_node_to_device(node, child_devices))
    return devices


def _macos_ioreg_node_to_device(node: _MacOSIONode, children: List[USBDevice]) -> USBDevice:
    location_id = _coerce_int(node.properties.get("locationID"))
    device_class = _coerce_int(node.properties.get("bDeviceClass"))

    dev = USBDevice(
        name=_first_value(
            node.properties.get("USB Product Name"),
            node.properties.get("kUSBProductString"),
            node.name,
            "Unknown",
        )
        or "Unknown",
        vendor_id=_format_hex_id(node.properties.get("idVendor")),
        product_id=_format_hex_id(node.properties.get("idProduct")),
        vendor_name=_first_value(
            node.properties.get("USB Vendor Name"),
            node.properties.get("kUSBVendorString"),
        ),
        serial=_first_value(
            node.properties.get("USB Serial Number"),
            node.properties.get("kUSBSerialNumberString"),
        ),
        speed=_normalise_ioreg_speed(
            node.properties.get("UsbLinkSpeed"),
            node.properties.get("Device Speed"),
            node.properties.get("USBSpeed"),
        ),
        bus=_macos_bus_from_location_id(location_id),
        address=_first_value(
            node.properties.get("USB Address"),
            node.properties.get("kUSBAddress"),
        ),
        device_class=_USB_CLASSES.get(f"{device_class:02x}", f"{device_class:02x}")
        if device_class is not None
        else None,
        max_power=_format_current_ma(node.properties.get("UsbPowerSinkAllocation")),
        version=_decode_bcd(node.properties.get("bcdUSB")),
        port=_format_location_id(location_id),
    )
    dev.children.extend(children)
    return dev


def _extract_hex(value: str) -> Optional[str]:
    m = re.search(r"0x([0-9a-fA-F]{4})", str(value))
    return m.group(1).lower() if m else (value.strip() or None)


def _format_hex_id(value: object) -> Optional[str]:
    numeric = _coerce_int(value)
    if numeric is not None:
        return f"{numeric:04x}"
    text = _stringify(value)
    return _extract_hex(text) if text else None


def _normalise_ioreg_speed(link_speed: object, *fallbacks: object) -> Optional[str]:
    bits_per_second = _coerce_int(link_speed)
    if bits_per_second is not None:
        if bits_per_second <= 2_000_000:
            return "Low Speed"
        if bits_per_second <= 20_000_000:
            return "Full Speed"
        if bits_per_second <= 600_000_000:
            return "High Speed"
        if bits_per_second <= 6_000_000_000:
            return "Super Speed"
        return "Super Speed+"

    speed_codes = {
        0: "Low Speed",
        1: "Full Speed",
        2: "High Speed",
        3: "Super Speed",
        4: "Super Speed+",
    }
    for value in fallbacks:
        numeric = _coerce_int(value)
        if numeric is not None and numeric in speed_codes:
            return speed_codes[numeric]
        text = _stringify(value)
        if text:
            return _normalise_speed(text)
    return None


def _normalise_speed(raw: str) -> Optional[str]:
    if not raw:
        return None
    low = raw.lower().replace("_", " ").strip()
    for label in ("super speed plus", "super speed", "high speed", "full speed", "low speed"):
        if label.replace(" ", "") in low.replace(" ", ""):
            return label.title()
    if "10" in low:
        return "Super Speed+ (10 Gbps)"
    if "5" in low:
        return "Super Speed (5 Gbps)"
    return raw


def _parse_ioreg_value(raw: str) -> object:
    raw = raw.strip()
    if raw.startswith('"') and raw.endswith('"'):
        return raw[1:-1]
    if raw == "Yes":
        return True
    if raw == "No":
        return False
    numeric = _coerce_int(raw)
    if numeric is not None:
        return numeric
    return raw


def _coerce_int(value: object) -> Optional[int]:
    if value is None:
        return None
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(text, 0)
        except ValueError:
            return None
    return None


def _stringify(value: object) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _first_value(*values: object) -> Optional[str]:
    for value in values:
        text = _stringify(value)
        if text:
            return text
    return None


def _strip_ioreg_location(name: str) -> str:
    return re.sub(r"@[0-9A-Fa-f]+$", "", name)


def _macos_bus_from_location_id(location_id: Optional[int]) -> Optional[str]:
    if location_id is None:
        return None
    bus = location_id >> 24
    return str(bus) if bus else None


def _format_location_id(location_id: Optional[int]) -> Optional[str]:
    if location_id is None:
        return None
    return f"0x{location_id:08x}"


def _format_current_ma(value: object) -> Optional[str]:
    current = _coerce_int(value)
    if current is None:
        return None
    return f"{current} mA"


def _decode_bcd(value: object) -> Optional[str]:
    numeric = _coerce_int(value)
    if numeric is None:
        return None
    digits = f"{numeric:04x}"
    return f"{int(digits[:2])}.{digits[2:]}"


# ---------------------------------------------------------------------------
# Linux
# ---------------------------------------------------------------------------

_SYSFS = Path("/sys/bus/usb/devices")


def _discover_linux() -> List[USBDevice]:
    if not _SYSFS.is_dir():
        return _discover_linux_lsusb()
    return _build_linux_tree()


def _build_linux_tree() -> List[USBDevice]:
    devices_by_path: dict[str, USBDevice] = {}
    root_buses: List[str] = []

    for entry in sorted(_SYSFS.iterdir()):
        name = entry.name
        # Skip interfaces like 1-1:1.0
        if ":" in name:
            continue
        dev = _read_sysfs_device(entry)
        devices_by_path[name] = dev
        # Root hubs are "usbN"
        if name.startswith("usb"):
            root_buses.append(name)

    # Build hierarchy: "1-2.3" is child of "1-2", "1-2" is child of "usb1"
    for path, dev in devices_by_path.items():
        if path.startswith("usb"):
            continue
        parent_path = _linux_parent_path(path)
        if parent_path and parent_path in devices_by_path:
            devices_by_path[parent_path].children.append(dev)

    return [devices_by_path[rb] for rb in sorted(root_buses) if rb in devices_by_path]


def _linux_parent_path(path: str) -> Optional[str]:
    # "1-2.3.4" -> "1-2.3"; "1-2" -> "usb1"
    if "." in path:
        return path.rsplit(".", 1)[0]
    m = re.match(r"(\d+)-", path)
    if m:
        return f"usb{m.group(1)}"
    return None


def _read_sysfs_device(path: Path) -> USBDevice:
    def _read(attr: str) -> Optional[str]:
        try:
            return (path / attr).read_text().strip() or None
        except (OSError, PermissionError):
            return None

    vid = _read("idVendor")
    pid = _read("idProduct")
    bclass = _read("bDeviceClass")
    speed_mbs = _read("speed")
    speed = f"{speed_mbs} Mbps" if speed_mbs else None

    return USBDevice(
        name=_read("product") or path.name,
        vendor_id=vid,
        product_id=pid,
        vendor_name=_read("manufacturer"),
        serial=_read("serial"),
        speed=speed,
        bus=_read("busnum"),
        address=_read("devnum"),
        device_class=_USB_CLASSES.get((bclass or "").lower(), bclass),
        driver=_read_driver(path),
        max_power=_read("bMaxPower"),
        version=_read("version"),
        port=path.name,
    )


def _read_driver(path: Path) -> Optional[str]:
    driver_link = path / "driver"
    try:
        if driver_link.is_symlink():
            return os.path.basename(os.readlink(str(driver_link)))
    except OSError:
        pass
    return None


def _discover_linux_lsusb() -> List[USBDevice]:
    """Fallback: parse lsusb output (flat list, no tree)."""
    try:
        raw = subprocess.check_output(["lsusb"], stderr=subprocess.DEVNULL, timeout=10)
    except (subprocess.SubprocessError, FileNotFoundError):
        return []
    devices: List[USBDevice] = []
    for line in raw.decode(errors="replace").splitlines():
        m = re.match(
            r"Bus\s+(\d+)\s+Device\s+(\d+):\s+ID\s+([0-9a-f]{4}):([0-9a-f]{4})\s+(.*)",
            line,
        )
        if m:
            devices.append(USBDevice(
                name=m.group(5).strip() or "Unknown",
                vendor_id=m.group(3),
                product_id=m.group(4),
                bus=m.group(1),
                address=m.group(2),
            ))
    return devices


# ---------------------------------------------------------------------------
# Windows
# ---------------------------------------------------------------------------

def _discover_windows() -> List[USBDevice]:
    return _discover_windows_powershell()


def _discover_windows_powershell() -> List[USBDevice]:
    ps_script = r"""
Get-CimInstance Win32_USBControllerDevice | ForEach-Object {
    $dep = $_.Dependent
    $ref = $dep.ToString()
    if ($ref -match 'DeviceID="(.+?)"') {
        $devId = $Matches[1] -replace '\\\\', '\\'
    } else { return }
    $dev = Get-CimInstance Win32_PnPEntity | Where-Object { $_.DeviceID -eq $devId } | Select-Object -First 1
    if (-not $dev) { return }
    $vid = ''; $pid = ''
    if ($devId -match 'VID_([0-9A-Fa-f]{4})') { $vid = $Matches[1].ToLower() }
    if ($devId -match 'PID_([0-9A-Fa-f]{4})') { $pid = $Matches[1].ToLower() }
    [PSCustomObject]@{
        Name = $dev.Name
        DeviceID = $devId
        VID = $vid
        PID = $pid
        Manufacturer = $dev.Manufacturer
        Description = $dev.Description
        Service = $dev.Service
        Status = $dev.Status
    }
} | ConvertTo-Json -Depth 3
"""
    try:
        raw = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command", ps_script],
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
    except (subprocess.SubprocessError, FileNotFoundError):
        return []

    text = raw.decode(errors="replace").strip()
    if not text:
        return []

    data = json.loads(text)
    if isinstance(data, dict):
        data = [data]

    hubs: dict[str, USBDevice] = {}
    orphans: List[USBDevice] = []

    for item in data:
        dev_id = item.get("DeviceID", "")
        dev = USBDevice(
            name=item.get("Name") or item.get("Description") or "Unknown",
            vendor_id=item.get("VID") or None,
            product_id=item.get("PID") or None,
            vendor_name=item.get("Manufacturer"),
            driver=item.get("Service"),
            port=dev_id,
        )
        if "hub" in (dev.name or "").lower():
            hubs[dev_id] = dev
        else:
            placed = False
            for hub_id, hub in hubs.items():
                if dev_id.startswith(hub_id.rsplit("\\", 1)[0]):
                    hub.children.append(dev)
                    placed = True
                    break
            if not placed:
                orphans.append(dev)

    result: List[USBDevice] = list(hubs.values())
    result.extend(orphans)
    return result
