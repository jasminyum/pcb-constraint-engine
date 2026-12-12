"""Team fabrication profiles.

A profile may lock a number only when this repository already ships that
number. PCBWay and Eurocircuits capability tables are not shipped, so those
profiles set the team layer count and, where the name states it, the copper
weight. They do not invent trace, space, via, or dielectric values.
"""

from __future__ import annotations

from dataclasses import dataclass

from pcb_automation.engine.vendors import JLCPCB_4L_7628, jlcpcb_limits


@dataclass(frozen=True)
class TeamProfile:
    id: str
    label: str
    manufacturer: str
    layer_count: int
    copper_oz: float | None
    inner_copper_oz: float | None
    min_trace_mm: float | None
    min_clearance_mm: float | None
    max_layers: int | None
    via_diameter_mm: float | None
    lock_process: bool
    impedance_preset: str | None
    er: float | None
    dielectric_height_mm: float | None
    source: str
    note: str


def _jlcpcb_4l() -> TeamProfile:
    limits = jlcpcb_limits(JLCPCB_4L_7628.layer_count, 1.0)
    return TeamProfile(
        id="jlcpcb_4l_standard",
        label="JLCPCB 4L Standard (0.5 oz inner)",
        manufacturer="JLCPCB",
        layer_count=4,
        copper_oz=1.0,
        inner_copper_oz=0.5,
        min_trace_mm=limits.min_trace_mm,
        min_clearance_mm=limits.min_clearance_mm,
        max_layers=limits.max_layers,
        via_diameter_mm=None,
        lock_process=True,
        impedance_preset=JLCPCB_4L_7628.name,
        er=JLCPCB_4L_7628.er,
        dielectric_height_mm=JLCPCB_4L_7628.dielectric_height_mm,
        source=(
            f"{limits.source}. Inner copper 0.5 oz is the JLCPCB multilayer default. "
            f"{JLCPCB_4L_7628.source}."
        ),
        note=(
            "Trace, space, copper, layer count, and the JLC04161H-7628 prepreg are locked. "
            "Via diameter is not in the shipped JLCPCB table, so it is not locked."
        ),
    )


_PROFILES: dict[str, TeamProfile] = {
    "jlcpcb_4l_standard": _jlcpcb_4l(),
    "pcbway_2l_industrial": TeamProfile(
        id="pcbway_2l_industrial",
        label="PCBWay 2L Industrial (2 oz copper)",
        manufacturer="PCBWay",
        layer_count=2,
        copper_oz=2.0,
        inner_copper_oz=None,
        min_trace_mm=None,
        min_clearance_mm=None,
        max_layers=None,
        via_diameter_mm=None,
        lock_process=False,
        impedance_preset=None,
        er=None,
        dielectric_height_mm=None,
        source="Team selection only. No PCBWay capability table is shipped.",
        note=(
            "Layer count is 2 and outer copper is 2 oz. PCBWay trace, space, and via "
            "limits are not in this tool. Enter the current PCBWay capability numbers "
            "before calculating."
        ),
    ),
    "eurocircuits_6l_high_speed": TeamProfile(
        id="eurocircuits_6l_high_speed",
        label="Eurocircuits 6L High-Speed",
        manufacturer="Eurocircuits",
        layer_count=6,
        copper_oz=None,
        inner_copper_oz=None,
        min_trace_mm=None,
        min_clearance_mm=None,
        max_layers=None,
        via_diameter_mm=None,
        lock_process=False,
        impedance_preset=None,
        er=None,
        dielectric_height_mm=None,
        source="Team selection only. No Eurocircuits capability table is shipped.",
        note=(
            "Layer count is 6. Copper weight, trace, space, via, and dielectric are not "
            "shipped for Eurocircuits. Enter the current Eurocircuits numbers. Impedance "
            "geometry is left empty."
        ),
    ),
}


def team_profiles() -> list[TeamProfile]:
    return list(_PROFILES.values())


def get_profile(profile_id: str | None) -> TeamProfile | None:
    if not profile_id:
        return None
    return _PROFILES.get(profile_id)
