"""USB device data model."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class USBDevice:
    name: str
    vendor_id: Optional[str] = None
    product_id: Optional[str] = None
    vendor_name: Optional[str] = None
    product_name: Optional[str] = None
    serial: Optional[str] = None
    speed: Optional[str] = None
    bus: Optional[str] = None
    address: Optional[str] = None
    device_class: Optional[str] = None
    driver: Optional[str] = None
    max_power: Optional[str] = None
    version: Optional[str] = None
    port: Optional[str] = None
    children: List[USBDevice] = field(default_factory=list)

    @property
    def id_pair(self) -> str:
        if self.vendor_id and self.product_id:
            return f"{self.vendor_id}:{self.product_id}"
        return ""
