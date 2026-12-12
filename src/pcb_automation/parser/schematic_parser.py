"""Turn an Altium Protel netlist and a BOM CSV into a design-input document.

Recognition is name matching only. Mains magnitude is 230 V RMS when the
net name does not carry a number. DDR and PCIe are recorded without an
impedance target; that target has to come from the user.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field

_PART = re.compile(r"\[(.*?)\]", re.DOTALL)
_NET = re.compile(r"\((.*?)\)", re.DOTALL)
_PIN = re.compile(r"^[A-Za-z][A-Za-z0-9_]*-\d+$")
_MAINS_NET = re.compile(
    r"^(AC_L|AC_N|MAINS(_HV)?|LINE|NEUTRAL|230V|230VAC|AC230)$",
    re.IGNORECASE,
)
_ISOLATION = ("optocoupler", "opto-coupler", "optocoupler", "transformer", "varistor", "mov", "moc")
_GROUND = re.compile(r"^(GND|AGND|DGND|GND_.*|VSS)$", re.IGNORECASE)
_RAILS: tuple[tuple[re.Pattern[str], float, str], ...] = (
    (re.compile(r"^(\+?3V3|\+?3\.3V|VCC3V3)$", re.IGNORECASE), 3.3, "SELV_3V3"),
    (re.compile(r"^(\+?5V|5V0|VCC5|VBUS)$", re.IGNORECASE), 5.0, "SELV_5V"),
    (re.compile(r"^(\+?12V|12V0)$", re.IGNORECASE), 12.0, "SELV_12V"),
    (re.compile(r"^(\+?24V|24V0)$", re.IGNORECASE), 24.0, "SELV_24V"),
)


@dataclass(frozen=True)
class ComponentRecord:
    designator: str
    footprint: str = ""
    description: str = ""


@dataclass(frozen=True)
class NetRecord:
    name: str
    pins: tuple[str, ...] = ()


@dataclass
class SchematicDiscovery:
    """A design-input document plus the sentence shown after an upload."""

    document: dict
    summary: str
    mains_nets: list[str] = field(default_factory=list)
    power_rails: list[str] = field(default_factory=list)
    interfaces: list[str] = field(default_factory=list)
    needs_target: list[str] = field(default_factory=list)

    @property
    def needs_impedance_target(self) -> bool:
        return bool(self.needs_target)


def analyze_schematic(netlist_text: str = "", bom_text: str = "") -> SchematicDiscovery:
    """Build a design-input document from a Protel netlist and an optional BOM."""
    components = _components(netlist_text, bom_text)
    nets = parse_protel_netlist(netlist_text) if netlist_text.strip() else []
    names = [net.name for net in nets]
    mains = [name for name in names if _MAINS_NET.fullmatch(name)]
    isolation = _isolation_parts(components)
    rails = _rails(names)
    grounds = [name for name in names if _GROUND.fullmatch(name)]
    pairs = _interfaces(names)

    voltages: list[dict] = []
    if mains or isolation:
        voltages.append(
            {
                "name": "Mains_HV",
                "kind": "mains_hv",
                "volts": 230,
                "waveform": "ac_rms",
                "nets": mains,
            }
        )
    if grounds and rails:
        rails[0]["nets"].extend(grounds)
    elif grounds and not rails:
        voltages.append(
            {
                "name": "SELV_LV",
                "kind": "selv",
                "volts": 0,
                "waveform": "dc",
                "nets": grounds,
            }
        )
    voltages.extend(rails)

    interfaces = []
    needs_target: list[str] = []
    for family, class_name, pair_names in pairs:
        item: dict = {"family": family, "diff_pair_class": class_name, "pairs": pair_names}
        interfaces.append(item)
        if family in {"ddr", "pcie"}:
            needs_target.append(family)

    if mains or isolation:
        if interfaces:
            pcb_type = "mixed_signal"
        else:
            pcb_type = "power_electronics"
    elif interfaces:
        pcb_type = "high_speed_digital"
    else:
        pcb_type = "general"

    notes = []
    if (mains or isolation) and not any(token in name.upper() for name in mains for token in ("230",)):
        notes.append("Mains magnitude was not in a net name; 230 V RMS is the nominal used for IPC-2221.")
    if needs_target:
        notes.append(
            "DDR and PCIe were recognized without an impedance target. Enter target_diff_ohm before calculating."
        )
    single_ended = _single_ended(names)
    if single_ended:
        notes.append("Single-ended nets were recognized and were not given an impedance target: " + ", ".join(single_ended) + ".")
    currents = _stated_currents(names, components)
    document = {
        "schema_version": "1.0.0",
        "units": "mm",
        "project_name": "",
        "pcb_type": pcb_type,
        "temperature_rise_c": 10,
        "altitude_m": 0,
        "spacing_profile": "external_uncoated",
        "copper_oz": 1,
        "voltages": voltages,
        "currents": currents,
        "interfaces": interfaces,
    }
    if notes:
        document["notes"] = " ".join(notes)
    summary = _summary(mains or isolation, rails, pairs, needs_target)
    return SchematicDiscovery(
        document=document,
        summary=summary,
        mains_nets=mains,
        power_rails=[item["name"] for item in rails],
        interfaces=[item["family"] for item in interfaces],
        needs_target=needs_target,
    )


def parse_protel_netlist(text: str) -> list[NetRecord]:
    """Read nets from an Altium Protel netlist. Parts in square brackets are ignored here."""
    nets: list[NetRecord] = []
    for block in _NET.findall(text):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        pins = tuple(line for line in lines[1:] if _PIN.fullmatch(line))
        nets.append(NetRecord(name=lines[0], pins=pins))
    return nets


def parse_bom_csv(text: str) -> list[ComponentRecord]:
    """Read designator, comment, description, and footprint columns from a BOM."""
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        return []
    fields = {_norm(name): name for name in reader.fieldnames if name}
    records: list[ComponentRecord] = []
    for row in reader:
        designator = _cell(row, fields, "designator")
        if not designator:
            continue
        description = " ".join(
            part
            for part in (
                _cell(row, fields, "comment"),
                _cell(row, fields, "description"),
            )
            if part
        )
        records.append(
            ComponentRecord(
                designator=designator,
                footprint=_cell(row, fields, "footprint"),
                description=description,
            )
        )
    return records


def _components(netlist_text: str, bom_text: str) -> list[ComponentRecord]:
    found: dict[str, ComponentRecord] = {}
    for record in parse_bom_csv(bom_text):
        found[record.designator] = record
    for block in _PART.findall(netlist_text):
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines:
            continue
        designator = lines[0]
        footprint = lines[1] if len(lines) > 1 else ""
        description = lines[2] if len(lines) > 2 else ""
        current = found.get(designator)
        if current is None:
            found[designator] = ComponentRecord(designator, footprint, description)
        elif description and description.lower() not in current.description.lower():
            found[designator] = ComponentRecord(
                designator,
                current.footprint or footprint,
                f"{current.description} {description}".strip(),
            )
    return list(found.values())


def _isolation_parts(components: list[ComponentRecord]) -> bool:
    for part in components:
        text = f"{part.footprint} {part.description}".lower()
        if any(token in text for token in _ISOLATION):
            return True
    return False


def _rails(names: list[str]) -> list[dict]:
    grouped: dict[str, dict] = {}
    for name in names:
        for pattern, volts, class_name in _RAILS:
            if pattern.fullmatch(name):
                bucket = grouped.setdefault(
                    class_name,
                    {
                        "name": class_name,
                        "kind": "selv",
                        "volts": volts,
                        "waveform": "dc",
                        "nets": [],
                    },
                )
                bucket["nets"].append(name)
                break
    return list(grouped.values())


def _interfaces(names: list[str]) -> list[tuple[str, str, list[str]]]:
    groups: dict[str, dict[str, str]] = {}
    order: list[str] = []
    for name in names:
        found = _classify_pair(name)
        if found is None:
            continue
        family, class_name, stem, polarity = found
        key = f"{family}:{class_name}"
        if key not in groups:
            groups[key] = {}
            order.append(key)
        groups[key].setdefault(stem, polarity)
    results = []
    for key in order:
        family, class_name = key.split(":", 1)
        stems = sorted(groups[key])
        results.append((family, class_name, stems))
    return results


def _classify_pair(name: str) -> tuple[str, str, str, str] | None:
    token = name.upper()
    if "USB" in token:
        for suffix, pole in (("DP", "P"), ("DM", "N"), ("D+", "P"), ("D-", "N")):
            if token.endswith(suffix) and len(token) > len(suffix):
                return "usb2", "usbdiff", _identifier(token[: -len(suffix)] or "USB"), pole
    polarity = ""
    stem = token
    for suffix, pole in (("_P", "P"), ("_N", "N"), ("+", "P"), ("-", "N")):
        if token.endswith(suffix) and len(token) > len(suffix):
            stem = token[: -len(suffix)]
            polarity = pole
            break
    if not polarity and token[-1:] in {"P", "N"} and len(token) > 2:
        stem = token[:-1]
        polarity = "P" if token.endswith("P") else "N"
    if not polarity:
        return None
    if token.startswith("ETH") or "ETHERNET" in token:
        return "ethernet", "ethdiff", _identifier(stem), polarity
    if token.startswith("HDMI"):
        return "hdmi", "hdmidiff", _identifier(stem), polarity
    if token.startswith("PCIE") or token.startswith("PCIEX"):
        return "pcie", "pciediff", _identifier(stem), polarity
    if token.startswith("DDR"):
        return "ddr", "ddrdiff", _identifier(stem), polarity
    return None


def _identifier(stem: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "", stem)
    if not cleaned or not cleaned[0].isalpha():
        cleaned = "P_" + cleaned
    return cleaned


def _single_ended(names: list[str]) -> list[str]:
    found = []
    for name in names:
        token = name.upper()
        if token.startswith("SPI") or token.startswith("RF_") or token == "RF":
            found.append(name)
    return found


def _stated_currents(names: list[str], components: list[ComponentRecord]) -> list[dict]:
    currents = []
    seen: set[str] = set()
    for name in names:
        match = re.search(r"(\d+(?:\.\d+)?)A\b", name, re.IGNORECASE)
        if not match:
            continue
        amperes = float(match.group(1))
        key = f"{name}:{amperes}"
        if key in seen or amperes <= 0:
            continue
        seen.add(key)
        currents.append({"net_class": _current_class(name), "current_a": amperes, "nets": [name]})
    for part in components:
        text = f"{part.description} {part.designator}"
        match = re.search(r"(\d+(?:\.\d+)?)\s*A\b", text, re.IGNORECASE)
        if not match:
            continue
        amperes = float(match.group(1))
        if amperes <= 0 or amperes in {float(item["current_a"]) for item in currents}:
            continue
        currents.append(
            {
                "net_class": _current_class(part.designator or "LOAD"),
                "current_a": amperes,
                "nets": [],
            }
        )
    return currents


def _current_class(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_]", "", name)
    if not cleaned or not cleaned[0].isalpha():
        cleaned = "I_" + cleaned
    return cleaned[:32]


def _summary(mains: bool, rails: list[dict], pairs: list[tuple[str, str, list[str]]], needs_target: list[str]) -> str:
    found: list[str] = []
    if mains:
        found.append("a 230 V mains net")
    labels = {
        "usb2": "USB 2.0",
        "ethernet": "Ethernet",
        "hdmi": "HDMI",
        "ddr": "DDR",
        "pcie": "PCIe",
    }
    for family, _, _ in pairs:
        found.append(f"a {labels.get(family, family)} interface")
    if rails:
        count = len(rails)
        noun = "power rail" if count == 1 else "power rails"
        found.append(f"{count} {noun}")
    if not found:
        return "Analyzed the schematic: no mains net, differential interface, or power rail was recognized."
    listing = _join(found)
    extra = ""
    if needs_target:
        extra = " DDR and PCIe still need an impedance target before calculation."
    return f"Analyzed the schematic: found {listing}. A draft design input is ready.{extra}"


def _join(items: list[str]) -> str:
    if len(items) == 1:
        return items[0]
    if len(items) == 2:
        return f"{items[0]} and {items[1]}"
    return ", ".join(items[:-1]) + f", and {items[-1]}"


def _norm(name: str) -> str:
    return re.sub(r"[^a-z]", "", name.lower())


def _cell(row: dict[str, str | None], fields: dict[str, str], logical: str) -> str:
    source = fields.get(logical)
    if source is None:
        return ""
    value = row.get(source) or ""
    return value.strip()
