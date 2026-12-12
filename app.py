"""Streamlit approval UI for the PCB rule engine.

Run from the project root:

    py -3 -m pip install streamlit pandas
    py -3 -m streamlit run app.py
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))

import pandas as pd
import streamlit as st

from pcb_automation.advisor import analyze_dfm, build_playbook
from pcb_automation.advisor.iec62368 import compare_mains_barrier, iec_scope_note
from pcb_automation.advisor.loop_constraints import (
    analyze_loops,
    loop_checklist_markdown,
    render_loop_altium_notes,
    render_loop_kicad,
)
from pcb_automation.assistant import (
    CopilotError,
    api_key_from_environment,
    describe_changes,
    explain_design,
    update_design,
)
from pcb_automation.engine.design_input import DesignInputError
from pcb_automation.engine.policy import KNOWN_FAMILIES
from pcb_automation.engine.rule_engine import EngineResult, evaluate, kpi_cards
from pcb_automation.engine.vendors import default_stackup_preset
from pcb_automation.export.eda_exporter import build_signoff, render_router_constraints
from pcb_automation.governance import (
    collect_deviations,
    dump_project_config,
    get_profile,
    load_project_config,
    team_profiles,
)
from pcb_automation.governance.deviations import clearance_gaps, preferred_widths
from pcb_automation.governance.project_config import ProjectConfigError
from pcb_automation.parser import analyze_schematic
from pcb_automation.rag import KnowledgeBase, KnowledgeError, format_passages
from pcb_automation.rag.knowledge_engine import document_excerpt
from pcb_automation.stackup_generator import render_stackupx
from pcb_automation.ui.demo_preset import half_bridge_demo
from pcb_automation.ui.editor import apply_tables, export_approved, tables_from_ruleset
from pcb_automation.ui.stackup_svg import render_stackup_svg, stackup_svg_height
from pcb_automation.ui.ui_components import inject_theme, render_deviation_banner, render_kpis
from pcb_automation.export import render_kicad_dru, render_rule_summary
from pcb_automation.ui.form import (
    PCB_TYPE_LABELS,
    SPACING_LABELS,
    build_design_payload,
    empty_design,
    parse_design,
)

_MANUFACTURERS = ["", "JLCPCB", "PCBWay", "Eurocircuits", "Other"]
SAMPLE_PATH = ROOT / "examples" / "sample_design_input.json"
SESSION_PATH = ROOT / "output" / "ui_session.json"
_VOLTAGE_COLUMNS = ["name", "kind", "volts", "waveform", "nets"]
_CURRENT_COLUMNS = ["net_class", "current_a", "nets"]
_INTERFACE_COLUMNS = [
    "family",
    "diff_pair_class",
    "target_diff_ohm",
    "max_uncoupled_length",
    "pairs",
]


def main() -> None:
    st.set_page_config(page_title="BoardSpec", layout="wide")
    _init_state()
    _apply_queued_design()
    _apply_queued_config()
    inject_theme()
    st.title("BoardSpec")
    st.caption(
        "Team profiles, IPC-2221C rules, and IEC 62368-1 comparison. "
        "The rule engine still calculates every clearance and trace width."
    )
    if st.button("Load Demo Preset: 400V/3kW Half-Bridge Power Converter", type="primary"):
        st.session_state.queued_design = half_bridge_demo()
        st.session_state.queued_clear_profile = True
        st.session_state.queued_calculate = True
        st.session_state.revision = "Rev 1.0"
        st.rerun()
    _sidebar()
    left, right = st.columns([0.58, 0.42], gap="large")
    with left:
        st.header("Design parameters")
        _input_panel()
    with right:
        _cockpit()
    _config_download()


def _init_state() -> None:
    if "designer_name" not in st.session_state:
        st.session_state.designer_name = ""
    if "revision" not in st.session_state:
        st.session_state.revision = ""
    if "team_profile" not in st.session_state:
        st.session_state.team_profile = ""
        st.session_state.applied_profile = ""
    if "deviation_unlock" not in st.session_state:
        st.session_state.deviation_unlock = False
    if "form_version" not in st.session_state:
        st.session_state.form_version = 0
        st.session_state.calc_id = 0
        saved = _load_persisted()
        if saved and saved.get("design"):
            st.session_state.netlist_text = saved.get("netlist_text", "")
            st.session_state.bom_text = saved.get("bom_text", "")
            st.session_state.designer_name = saved.get("designer") or ""
            st.session_state.revision = saved.get("revision") or ""
            st.session_state.team_profile = saved.get("team_profile") or ""
            st.session_state.applied_profile = st.session_state.team_profile
            st.session_state.deviation_unlock = bool(saved.get("deviation_unlock"))
            _remember_design(saved["design"])
            try:
                _calculate(saved["design"])
            except (DesignInputError, ValueError):
                pass
        else:
            _remember_design(empty_design())


def _load_sample() -> None:
    document = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
    _remember_design(document)
    st.session_state.form_version += 1
    try:
        _calculate(document)
    except Exception as exc:
        st.session_state.calc_error = str(exc)
        st.session_state.ruleset = None
        st.session_state.decisions = []


def _queue_design(document: dict) -> None:
    """Store a design to apply on the next run, before the form widgets exist."""
    st.session_state.queued_design = document


def _apply_queued_config() -> None:
    config = st.session_state.pop("queued_config", None)
    if config is None:
        return
    st.session_state.designer_name = config.designer
    st.session_state.revision = config.revision
    st.session_state.team_profile = config.team_profile
    st.session_state.applied_profile = config.team_profile
    _remember_design(config.design)
    st.session_state.form_version += 1
    try:
        _calculate(config.design)
    except (DesignInputError, ValueError) as exc:
        st.session_state.calc_error = str(exc)


def _apply_queued_design() -> None:
    if st.session_state.pop("clear_chat_message", False):
        st.session_state.chat_message = ""
    if st.session_state.pop("queued_clear_profile", False):
        st.session_state.team_profile = ""
        st.session_state.applied_profile = ""
        st.session_state.deviation_unlock = False
    document = st.session_state.pop("queued_design", None)
    calculate = st.session_state.pop("queued_calculate", False)
    if document is None:
        return
    _remember_design(document)
    st.session_state.form_version += 1
    if calculate:
        try:
            _calculate(document)
        except (DesignInputError, ValueError) as exc:
            st.session_state.calc_error = str(exc)
            st.session_state.ruleset = None
            st.session_state.decisions = []


def _remember_design(document: dict) -> None:
    st.session_state.design = document
    st.session_state.project_name = document.get("project_name") or ""
    pcb_type = document.get("pcb_type") or "general"
    st.session_state.pcb_type = pcb_type if pcb_type in PCB_TYPE_LABELS else "general"
    units = document.get("units") or "mm"
    st.session_state.units = units if units in {"mm", "mil"} else "mm"
    manufacturer = document.get("manufacturer") or ""
    if manufacturer in set(_MANUFACTURERS):
        st.session_state.manufacturer_choice = manufacturer
        st.session_state.manufacturer_custom = ""
    else:
        st.session_state.manufacturer_choice = "Other"
        st.session_state.manufacturer_custom = manufacturer
    st.session_state.temperature_rise_c = _float_or(document.get("temperature_rise_c"), 10)
    st.session_state.altitude_m = _float_or(document.get("altitude_m"), 0)
    spacing = document.get("spacing_profile") or "external_uncoated"
    st.session_state.spacing_profile = spacing if spacing in SPACING_LABELS else "external_uncoated"
    st.session_state.copper_oz = _float_or(document.get("copper_oz"), 1)
    layer_count = document.get("layer_count")
    st.session_state.force_layers = layer_count is not None
    st.session_state.layer_count = int(layer_count) if layer_count is not None else 4
    inner = document.get("inner_copper_oz")
    st.session_state.inner_copper_enabled = inner is not None
    st.session_state.inner_copper_oz = float(inner if inner is not None else 0.5)
    st.session_state.notes = document.get("notes", "")
    fabrication = document.get("fabrication") or {}
    st.session_state.fab_trace = _text_number(fabrication.get("min_trace"))
    st.session_state.fab_clearance = _text_number(fabrication.get("min_clearance"))
    st.session_state.fab_layers = _text_number(fabrication.get("max_layers"))
    impedance = document.get("impedance") or {}
    st.session_state.use_impedance = bool(impedance)
    st.session_state.imp_er = _text_number(impedance.get("er"))
    st.session_state.imp_height = _text_number(impedance.get("dielectric_height"))
    st.session_state.imp_plane = _text_number(impedance.get("plane_spacing"))
    st.session_state.imp_structure = impedance.get("structure", "microstrip")
    st.session_state.imp_preset = impedance.get("preset", "")
    st.session_state.voltage_rows = _rows(document.get("voltages"), _VOLTAGE_COLUMNS)
    st.session_state.current_rows = _rows(document.get("currents"), _CURRENT_COLUMNS)
    st.session_state.interface_rows = _rows(document.get("interfaces"), _INTERFACE_COLUMNS)
    _persist_session()


def _input_panel() -> None:
    locked = _process_locked()
    meta_left, meta_middle, meta_right = st.columns(3)
    with meta_left:
        st.text_input("Project name", key="project_name")
    with meta_middle:
        st.text_input("Designer", key="designer_name")
    with meta_right:
        st.text_input("Revision", key="revision")
    st.selectbox("Board type", list(PCB_TYPE_LABELS), format_func=PCB_TYPE_LABELS.get, key="pcb_type")
    st.selectbox("Units", ["mm", "mil"], key="units")
    st.selectbox(
        "Manufacturer",
        _MANUFACTURERS,
        key="manufacturer_choice",
        disabled=locked,
    )
    if st.session_state.manufacturer_choice == "Other":
        st.text_input("Manufacturer name", key="manufacturer_custom")
    st.number_input("Temperature rise (°C)", min_value=0.1, key="temperature_rise_c")
    st.number_input("Altitude (m)", min_value=0.0, key="altitude_m")
    st.selectbox(
        "Conductor spacing profile",
        list(SPACING_LABELS),
        format_func=SPACING_LABELS.get,
        key="spacing_profile",
    )
    st.number_input("Outer copper (oz)", min_value=0.1, step=0.5, key="copper_oz", disabled=locked)
    st.checkbox("Force layer count", key="force_layers", disabled=locked)
    if st.session_state.force_layers:
        st.number_input("Layer count", min_value=2, max_value=32, step=2, key="layer_count", disabled=locked)
    st.checkbox("Set inner copper separately", key="inner_copper_enabled", disabled=locked)
    if st.session_state.inner_copper_enabled:
        st.number_input(
            "Inner copper (oz)", min_value=0.1, step=0.5, key="inner_copper_oz", disabled=locked
        )
    if locked:
        st.caption("Process values are locked by the team profile. Allow a deviation in the sidebar to edit them.")
    st.text_area("Notes", key="notes")

    version = st.session_state.form_version
    st.subheader("Voltages")
    voltages = st.data_editor(
        _frame(st.session_state.voltage_rows, _VOLTAGE_COLUMNS),
        num_rows="dynamic",
        key=f"voltages-{version}",
        column_config={
            "name": st.column_config.TextColumn("Class name"),
            "kind": st.column_config.SelectboxColumn("Kind", options=["mains_hv", "selv"]),
            "volts": st.column_config.NumberColumn("Voltage", min_value=0.0),
            "waveform": st.column_config.SelectboxColumn("Waveform", options=["dc", "ac_rms"]),
            "nets": st.column_config.TextColumn("Nets (comma-separated)"),
        },
        width="stretch",
        hide_index=True,
    )
    st.subheader("Currents")
    currents = st.data_editor(
        _frame(st.session_state.current_rows, _CURRENT_COLUMNS),
        num_rows="dynamic",
        key=f"currents-{version}",
        column_config={
            "net_class": st.column_config.TextColumn("Net class"),
            "current_a": st.column_config.NumberColumn("Current (A)", min_value=0.0),
            "nets": st.column_config.TextColumn("Nets (comma-separated)"),
        },
        width="stretch",
        hide_index=True,
    )
    st.subheader("Interfaces")
    interfaces = st.data_editor(
        _frame(st.session_state.interface_rows, _INTERFACE_COLUMNS),
        num_rows="dynamic",
        key=f"interfaces-{version}",
        column_config={
            "family": st.column_config.SelectboxColumn("Family", options=sorted(KNOWN_FAMILIES)),
            "diff_pair_class": st.column_config.TextColumn("Pair class"),
            "target_diff_ohm": st.column_config.NumberColumn("Target (ohm)", min_value=0.0),
            "max_uncoupled_length": st.column_config.NumberColumn("Uncoupled length"),
            "pairs": st.column_config.TextColumn("Pair names"),
        },
        width="stretch",
        hide_index=True,
    )
    with st.expander("Fabrication limits"):
        st.text_input("Minimum trace", key="fab_trace", placeholder="published table if blank", disabled=locked)
        st.text_input("Minimum clearance", key="fab_clearance", disabled=locked)
        st.text_input("Maximum layers", key="fab_layers", disabled=locked)
    with st.expander("Impedance geometry"):
        st.checkbox("Send geometry", key="use_impedance", disabled=locked)
        st.text_input("εr", key="imp_er", disabled=locked)
        st.text_input("Dielectric height", key="imp_height", disabled=locked)
        st.text_input("Plane spacing (stripline)", key="imp_plane", disabled=locked)
        st.selectbox("Structure", ["microstrip", "stripline"], key="imp_structure", disabled=locked)
        st.text_input("Preset", key="imp_preset", placeholder="jlcpcb_4l_7628", disabled=locked)

    try:
        _publish_config(voltages, currents, interfaces)
    except (DesignInputError, ValueError):
        pass
    if st.button("Calculate", type="primary"):
        try:
            payload = _payload(voltages, currents, interfaces)
            _calculate(payload)
        except (DesignInputError, ValueError) as exc:
            st.session_state.calc_error = str(exc)
        else:
            st.session_state.calc_error = ""
            st.rerun()
    if st.session_state.get("calc_error"):
        st.error(st.session_state.calc_error)


def _decision_panel() -> None:
    decisions = st.session_state.get("decisions") or []
    if not decisions:
        st.info("Decisions appear here after a calculation.")
        return
    for decision in decisions:
        body = f"**{decision.value}**\n\n{decision.summary}\n\nBasis: {decision.standard}"
        outside = "IEC 62368-1" in decision.summary or decision.extrapolated
        if outside:
            st.warning(body)
        else:
            st.info(body)
    _iec_panel()


def _iec_panel() -> None:
    ruleset = st.session_state.get("ruleset")
    document = st.session_state.get("design")
    if ruleset is None or not document:
        return
    try:
        design = parse_design(document)
    except (DesignInputError, ValueError):
        return
    comparison = compare_mains_barrier(
        design,
        EngineResult(ruleset=ruleset, decisions=st.session_state.get("decisions") or []),
    )
    note = iec_scope_note(design)
    if note:
        st.warning(note)
    if comparison is None:
        return
    st.subheader("IEC 62368-1 comparison")
    st.markdown(comparison.markdown())
    st.caption("These table cells are not the IPC-2221C clearance and are not written into the .RUL file.")


def _table_panel() -> dict | None:
    ruleset = st.session_state.get("ruleset")
    if ruleset is None:
        st.info("The stackup and rules open after a calculation.")
        return None
    tables = tables_from_ruleset(ruleset)
    version = st.session_state.calc_id
    units = ruleset.units
    st.caption(f"Lengths are in {units}. Changing a layer function rebuilds the class script.")
    st.subheader("Layer stackup")
    stackup = st.data_editor(
        _frame(tables["stackup"], ["index", "name", "function", "copper_weight_oz"]),
        num_rows="fixed",
        disabled=["index"],
        key=f"stackup-{version}",
        column_config={
            "index": st.column_config.NumberColumn("No"),
            "name": st.column_config.TextColumn("Name"),
            "function": st.column_config.SelectboxColumn(
                "Function", options=["HighSpeed", "Power", "GND", "Signal"]
            ),
            "copper_weight_oz": st.column_config.NumberColumn("Copper (oz)", min_value=0.0),
        },
        width="stretch",
        hide_index=True,
    )
    st.subheader("Rules")
    rules = st.data_editor(
        _frame(tables["rules"], list(tables["rules"][0].keys()) if tables["rules"] else ["index"]),
        num_rows="fixed",
        disabled=["index", "kind"],
        key=f"rules-{version}",
        column_config={
            "index": st.column_config.NumberColumn("No"),
            "kind": st.column_config.TextColumn("Kind"),
            "name": st.column_config.TextColumn("Name"),
            "gap": st.column_config.NumberColumn("Gap", format="%.4f"),
            "min_width": st.column_config.NumberColumn("Min trace", format="%.4f"),
            "preferred_width": st.column_config.NumberColumn("Preferred trace", format="%.4f"),
            "max_width": st.column_config.NumberColumn("Max trace", format="%.4f"),
            "min_gap": st.column_config.NumberColumn("Min pair gap", format="%.4f"),
            "preferred_gap": st.column_config.NumberColumn("Preferred pair gap", format="%.4f"),
            "max_gap": st.column_config.NumberColumn("Max pair gap", format="%.4f"),
            "max_uncoupled_length": st.column_config.NumberColumn("Uncoupled length", format="%.4f"),
            "enabled": st.column_config.CheckboxColumn("Enabled"),
            "comment": st.column_config.TextColumn("Comment"),
        },
        width="stretch",
        hide_index=True,
    )
    st.subheader("Net and pair classes")
    st.caption("These names are written into create_classes.pas.")
    net_classes = st.data_editor(
        _frame(tables["net_classes"], ["name", "nets"]),
        num_rows="fixed",
        key=f"nets-{version}",
        column_config={
            "name": st.column_config.TextColumn("Net class"),
            "nets": st.column_config.TextColumn("Nets (comma-separated)"),
        },
        width="stretch",
        hide_index=True,
    )
    diff_classes = st.data_editor(
        _frame(tables["diff_pair_classes"], ["name", "pairs"]),
        num_rows="fixed",
        key=f"pairs-{version}",
        column_config={
            "name": st.column_config.TextColumn("Pair class"),
            "pairs": st.column_config.TextColumn("Pair names (comma-separated)"),
        },
        width="stretch",
        hide_index=True,
    )
    return {
        "stackup": _records(stackup),
        "rules": _records(rules),
        "net_classes": _records(net_classes),
        "diff_pair_classes": _records(diff_classes),
    }


def _approval_panel(edited: dict | None) -> None:
    if edited is None:
        st.info("Calculate before generating output.")
        return
    signature = _table_signature(edited)
    if st.button("Approve and generate output"):
        try:
            approved = apply_tables(st.session_state.ruleset, edited)
            rul_text, pas_text = export_approved(approved)
        except Exception as exc:
            st.session_state.approve_error = str(exc)
            st.session_state.pop("rul_bytes", None)
            st.session_state.pop("pas_bytes", None)
            st.session_state.approved_signature = ""
        else:
            st.session_state.approve_error = ""
            st.session_state.approved_signature = signature
            st.session_state.rul_bytes = rul_text.encode("latin-1")
            st.session_state.pas_bytes = pas_text.encode("ascii")
            st.session_state.stackup_bytes = _stackup_bytes(approved)
            _store_review_files(approved)
    if st.session_state.get("approve_error"):
        st.error(st.session_state.approve_error)
    current = st.session_state.get("approved_signature")
    if current and current != signature:
        st.info("The tables changed after approval. Approve again before downloading.")
        return
    if st.session_state.get("rul_bytes") and st.session_state.get("pas_bytes"):
        guide = _guide_text()
        download_left, download_middle, download_right = st.columns(3)
        with download_left:
            st.download_button(
                "Download rules.RUL",
                data=st.session_state.rul_bytes,
                file_name="rules.RUL",
                mime="text/plain",
            )
        with download_middle:
            st.download_button(
                "Download create_classes.pas",
                data=st.session_state.pas_bytes,
                file_name="create_classes.pas",
                mime="text/plain",
            )
        with download_right:
            st.download_button(
                "Download DESIGN_GUIDE.md",
                data=guide.encode("utf-8"),
                file_name="DESIGN_GUIDE.md",
                mime="text/markdown",
            )
        if st.session_state.get("stackup_bytes"):
            st.download_button(
                "Download stackup.stackupx",
                data=st.session_state.stackup_bytes,
                file_name="stackup.stackupx",
                mime="application/xml",
            )
        extra_left, extra_middle, extra_right = st.columns(3)
        with extra_left:
            if st.session_state.get("dru_bytes"):
                st.download_button(
                    "Download rules.kicad_dru",
                    data=st.session_state.dru_bytes,
                    file_name="rules.kicad_dru",
                    mime="text/plain",
                )
        with extra_middle:
            if st.session_state.get("summary_bytes"):
                st.download_button(
                    "Download rules_summary.txt",
                    data=st.session_state.summary_bytes,
                    file_name="rules_summary.txt",
                    mime="text/plain",
                )
        with extra_right:
            if st.session_state.get("report_bytes"):
                st.download_button(
                    "Download DESIGN_REVIEW.md",
                    data=st.session_state.report_bytes,
                    file_name="DESIGN_REVIEW.md",
                    mime="text/markdown",
                )
        if st.session_state.get("report_pdf"):
            st.download_button(
                "Download DESIGN_REVIEW.pdf",
                data=st.session_state.report_pdf,
                file_name="DESIGN_REVIEW.pdf",
                mime="application/pdf",
            )
        if st.session_state.get("report_html"):
            st.download_button(
                "Download DESIGN_REVIEW.html",
                data=st.session_state.report_html,
                file_name="DESIGN_REVIEW.html",
                mime="text/html",
            )


def _store_review_files(ruleset) -> None:
    document = st.session_state.get("design") or {}
    try:
        design = parse_design(document)
    except (DesignInputError, ValueError):
        return
    result = EngineResult(ruleset=ruleset, decisions=st.session_state.get("decisions") or [])
    signoff = build_signoff(
        design,
        result,
        st.session_state.get("current_deviations") or [],
        designer=st.session_state.get("designer_name", ""),
        revision=st.session_state.get("revision", ""),
    )
    st.session_state.dru_bytes = signoff.kicad_dru.encode("utf-8")
    st.session_state.summary_bytes = signoff.summary.encode("utf-8")
    st.session_state.report_bytes = signoff.markdown.encode("utf-8")
    st.session_state.report_html = signoff.html.encode("utf-8")
    st.session_state.report_pdf = signoff.pdf


def _persist_session() -> None:
    design = st.session_state.get("design")
    if not isinstance(design, dict):
        return
    SESSION_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "design": design,
        "netlist_text": st.session_state.get("netlist_text", ""),
        "bom_text": st.session_state.get("bom_text", ""),
        "designer": st.session_state.get("designer_name", ""),
        "revision": st.session_state.get("revision", ""),
        "team_profile": st.session_state.get("team_profile", ""),
        "deviation_unlock": bool(st.session_state.get("deviation_unlock")),
    }
    SESSION_PATH.write_text(json.dumps(payload), encoding="utf-8")


def _load_persisted() -> dict | None:
    if not SESSION_PATH.is_file():
        return None
    try:
        payload = json.loads(SESSION_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return payload if isinstance(payload, dict) else None


def _calculate(payload: dict) -> None:
    result = evaluate(parse_design(payload))
    st.session_state.design = payload
    st.session_state.ruleset = result.ruleset
    st.session_state.decisions = result.decisions
    st.session_state.baseline_gaps = clearance_gaps(result.ruleset)
    st.session_state.baseline_widths = preferred_widths(result.ruleset)
    st.session_state.calc_id = st.session_state.get("calc_id", 0) + 1
    st.session_state.calc_error = ""
    st.session_state.approve_error = ""
    st.session_state.pop("rul_bytes", None)
    st.session_state.pop("pas_bytes", None)
    _persist_session()


def _payload(voltages, currents, interfaces) -> dict:
    choice = st.session_state.manufacturer_choice
    if choice == "Other":
        manufacturer = st.session_state.manufacturer_custom
    else:
        manufacturer = choice
    fabrication = {
        "min_trace": _optional_text(st.session_state.fab_trace),
        "min_clearance": _optional_text(st.session_state.fab_clearance),
        "max_layers": _optional_int(st.session_state.fab_layers),
    }
    impedance = None
    if st.session_state.use_impedance:
        impedance = {
            "er": _optional_text(st.session_state.imp_er),
            "dielectric_height": _optional_text(st.session_state.imp_height),
            "plane_spacing": _optional_text(st.session_state.imp_plane),
            "structure": st.session_state.imp_structure,
            "preset": st.session_state.imp_preset.strip(),
        }
    return build_design_payload(
        project_name=st.session_state.project_name,
        pcb_type=st.session_state.pcb_type,
        units=st.session_state.units,
        manufacturer=manufacturer or None,
        temperature_rise_c=float(st.session_state.temperature_rise_c),
        altitude_m=float(st.session_state.altitude_m),
        spacing_profile=st.session_state.spacing_profile,
        copper_oz=float(st.session_state.copper_oz),
        layer_count=int(st.session_state.layer_count) if st.session_state.force_layers else None,
        inner_copper_oz=(
            float(st.session_state.inner_copper_oz)
            if st.session_state.inner_copper_enabled
            else None
        ),
        notes=st.session_state.notes,
        voltages=_records(voltages),
        currents=_records(currents),
        interfaces=_records(interfaces),
        fabrication=fabrication,
        impedance=impedance,
    )


def _frame(rows: list[dict], columns: list[str]):
    if not rows:
        return pd.DataFrame(columns=columns)
    return pd.DataFrame(rows, columns=columns)


def _records(frame) -> list[dict]:
    if frame is None:
        return []
    return frame.to_dict(orient="records")


def _rows(items: list[dict] | None, columns: list[str]) -> list[dict]:
    rows = []
    for item in items or []:
        row = {}
        for column in columns:
            value = item.get(column, "")
            if isinstance(value, list):
                value = ", ".join(str(part) for part in value)
            row[column] = value
        rows.append(row)
    return rows


def _table_signature(tables: dict) -> str:
    return json.dumps(tables, sort_keys=True, default=_json_default, ensure_ascii=True)


def _json_default(value):
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _float_or(value, default: float) -> float:
    if value is None or value == "":
        return float(default)
    return float(value)


def _text_number(value) -> str:
    if value is None or value == "":
        return ""
    return str(value)


def _optional_text(value: str):
    text = value.strip().replace(",", ".")
    if not text:
        return None
    return float(text)


def _optional_int(value: str):
    number = _optional_text(value)
    if number is None:
        return None
    return int(number)


def _cockpit() -> None:
    ruleset = st.session_state.get("ruleset")
    result = None
    if ruleset is not None:
        result = EngineResult(ruleset=ruleset, decisions=st.session_state.get("decisions") or [])
    render_kpis(kpi_cards(result))
    _stackup_drawing(ruleset)
    _loop_card()
    tab_decisions, tab_eda, tab_router, tab_chat = st.tabs(
        [
            "1. Decisions and safety",
            "2. Altium / KiCad rules",
            "3. Router constraints",
            "4. Team assistant",
        ]
    )
    edited = None
    deviations = _current_deviations(None)
    with tab_eda:
        edited = _table_panel()
        deviations = _current_deviations(edited["rules"] if edited else None)
        st.session_state.current_deviations = deviations
        _eda_preview(edited)
        _approval_panel(edited)
    with tab_router:
        _router_panel(edited)
    with tab_decisions:
        render_deviation_banner(deviations)
        _decision_panel()
        _playbook_panel()
        _dfm_panel()
    with tab_chat:
        st.header("Team assistant")
        _chat_panel()


def _stackup_drawing(ruleset) -> None:
    if ruleset is None or ruleset.stackup is None:
        st.caption("The stackup drawing appears after a calculation.")
        return
    preset = None
    document = st.session_state.get("design") or {}
    try:
        preset = default_stackup_preset(
            parse_design(document).manufacturer,
            ruleset.stackup.layer_count,
        )
    except (DesignInputError, ValueError):
        preset = None
    svg = render_stackup_svg(ruleset.stackup, preset)
    st.components.v1.html(svg, height=stackup_svg_height(ruleset.stackup) + 12, scrolling=False)


def _eda_preview(edited: dict | None) -> None:
    ruleset = st.session_state.get("ruleset")
    if ruleset is None:
        st.info("Calculate to preview Altium and KiCad rules.")
        return
    preview = ruleset
    if edited is not None:
        try:
            preview = apply_tables(ruleset, edited)
        except Exception:
            preview = ruleset
    loops = _active_loops()
    st.caption("Altium rule summary. Lengths are millimetres.")
    st.code(render_rule_summary(preview) + render_loop_altium_notes(preview, loops), language="text")
    st.caption("KiCad 7/8 custom rules.")
    st.code(render_kicad_dru(preview) + render_loop_kicad(preview, loops), language="text")


def _router_panel(edited: dict | None) -> None:
    ruleset = st.session_state.get("ruleset")
    if ruleset is None:
        st.info("Calculate to produce router constraints.")
        return
    preview = ruleset
    if edited is not None:
        try:
            preview = apply_tables(ruleset, edited)
        except Exception:
            preview = ruleset
    st.caption(
        "Copy either block into an external PCB auto-router. "
        "Both are the calculated ruleset, with lengths in millimetres."
    )
    loops = _active_loops()
    st.subheader("JSON")
    st.code(render_router_constraints(preview, loops), language="json")
    st.subheader("KiCad .kicad_dru")
    st.code(render_kicad_dru(preview) + render_loop_kicad(preview, loops), language="text")


def _loop_card() -> None:
    loops = _active_loops()
    if not loops:
        return
    with st.container(border=True):
        st.markdown("**High di/dt & dv/dt Loop Analysis**")
        st.markdown(loop_checklist_markdown(loops))


def _active_loops():
    document = st.session_state.get("design") or {}
    try:
        design = parse_design(document)
    except (DesignInputError, ValueError):
        return []
    return analyze_loops(design, bom_text=st.session_state.get("bom_text") or "")


def _current_deviations(edited_rules: list[dict] | None):
    profile = get_profile(st.session_state.get("applied_profile"))
    layer_count = int(st.session_state.layer_count) if st.session_state.get("force_layers") else None
    inner = (
        float(st.session_state.inner_copper_oz)
        if st.session_state.get("inner_copper_enabled")
        else None
    )
    return collect_deviations(
        profile=profile,
        force_layers=bool(st.session_state.get("force_layers")),
        layer_count=layer_count,
        copper_oz=float(st.session_state.get("copper_oz") or 0),
        inner_copper_oz=inner,
        min_trace=_optional_text(st.session_state.get("fab_trace") or ""),
        min_clearance=_optional_text(st.session_state.get("fab_clearance") or ""),
        baseline_gaps=st.session_state.get("baseline_gaps") or {},
        baseline_widths=st.session_state.get("baseline_widths") or {},
        edited_rules=edited_rules,
    )


def _process_locked() -> bool:
    profile = get_profile(st.session_state.get("applied_profile"))
    if profile is None or not profile.lock_process:
        return False
    return not bool(st.session_state.get("deviation_unlock"))


def _publish_config(voltages, currents, interfaces) -> None:
    payload = _payload(voltages, currents, interfaces)
    st.session_state.design = payload
    st.session_state.voltage_rows = _rows(payload.get("voltages"), _VOLTAGE_COLUMNS)
    st.session_state.current_rows = _rows(payload.get("currents"), _CURRENT_COLUMNS)
    st.session_state.interface_rows = _rows(payload.get("interfaces"), _INTERFACE_COLUMNS)
    st.session_state.live_config_text = dump_project_config(
        payload,
        designer=st.session_state.get("designer_name", ""),
        revision=st.session_state.get("revision", ""),
        team_profile=st.session_state.get("applied_profile") or "",
    )
    _persist_session()


def _apply_team_profile(profile_id: str) -> None:
    profile = get_profile(profile_id)
    if profile is None:
        return
    _set_manufacturer(profile.manufacturer)
    st.session_state.force_layers = True
    st.session_state.layer_count = int(profile.layer_count)
    if profile.copper_oz is not None:
        st.session_state.copper_oz = float(profile.copper_oz)
    if profile.inner_copper_oz is None:
        st.session_state.inner_copper_enabled = False
    else:
        st.session_state.inner_copper_enabled = True
        st.session_state.inner_copper_oz = float(profile.inner_copper_oz)
    if profile.min_trace_mm is None:
        st.session_state.fab_trace = ""
        st.session_state.fab_clearance = ""
        st.session_state.fab_layers = ""
    else:
        st.session_state.fab_trace = str(profile.min_trace_mm)
        st.session_state.fab_clearance = str(profile.min_clearance_mm)
        st.session_state.fab_layers = str(profile.max_layers)
    if profile.impedance_preset:
        st.session_state.use_impedance = True
        st.session_state.imp_er = str(profile.er)
        st.session_state.imp_height = str(profile.dielectric_height_mm)
        st.session_state.imp_plane = ""
        st.session_state.imp_structure = "microstrip"
        st.session_state.imp_preset = profile.impedance_preset
    else:
        st.session_state.use_impedance = False
        st.session_state.imp_er = ""
        st.session_state.imp_height = ""
        st.session_state.imp_plane = ""
        st.session_state.imp_preset = ""


def _set_manufacturer(name: str) -> None:
    if name in set(_MANUFACTURERS):
        st.session_state.manufacturer_choice = name
        st.session_state.manufacturer_custom = ""
    else:
        st.session_state.manufacturer_choice = "Other"
        st.session_state.manufacturer_custom = name


def _sidebar() -> None:
    with st.sidebar:
        st.header("Gemini")
        if "gemini_api_key" not in st.session_state:
            st.session_state.gemini_api_key = api_key_from_environment()
        st.text_input("GEMINI_API_KEY", type="password", key="gemini_api_key")
        if (st.session_state.get("gemini_api_key") or "").strip():
            st.success("Gemini key is set. Chat and indexing are available.")
        else:
            st.warning("No GEMINI_API_KEY. Chat and indexing are off. The netlist parser and rule engine still run.")
        st.header("Team knowledge base")
        st.caption(
            "Shared guides are embedded with gemini-embedding-001. "
            "The free tier allows 100 passages a minute, so a large PDF pauses between batches."
        )
        st.file_uploader(
            "Upload a document",
            type=["pdf", "md", "txt"],
            accept_multiple_files=True,
            key="knowledge_uploads",
        )
        key_ready = bool((st.session_state.get("gemini_api_key") or "").strip())
        if st.button("Update index", disabled=not key_ready):
            _update_knowledge_index(force=False)
        if st.button("Force re-index", disabled=not key_ready):
            _update_knowledge_index(force=True)
        if st.button("Clear index"):
            _clear_knowledge_index()
        _indexed_documents()
        if st.session_state.get("knowledge_status"):
            st.caption(st.session_state.knowledge_status)
        st.header("Team profile")
        labels = {"": "No team profile"}
        labels.update({item.id: item.label for item in team_profiles()})
        st.selectbox(
            "Company profile",
            [""] + [item.id for item in team_profiles()],
            format_func=labels.get,
            key="team_profile",
        )
        selected = st.session_state.team_profile
        if selected != st.session_state.get("applied_profile"):
            st.session_state.applied_profile = selected
            if selected:
                _apply_team_profile(selected)
                st.session_state.form_version += 1
            st.rerun()
        chosen = get_profile(selected)
        if chosen is not None:
            st.caption(chosen.note)
        st.checkbox("Allow a deviation from the team profile", key="deviation_unlock")
        st.header("Schematic and BOM")
        _schematic_upload()
        st.header("Project config")
        _config_uploader()
        if st.button("Load sample", key="load_sample"):
            _load_sample()
            st.rerun()


def _config_uploader() -> None:
    uploaded = st.file_uploader("Load project_rules_config.json", type=["json"], key="config_upload")
    if uploaded is None:
        return
    token = f"{uploaded.name}:{uploaded.size}"
    if token == st.session_state.get("config_token"):
        return
    try:
        config = load_project_config(uploaded.getvalue().decode("utf-8", errors="replace"))
    except (ProjectConfigError, DesignInputError, ValueError) as exc:
        st.session_state.calc_error = str(exc)
        st.session_state.config_token = token
        return
    st.session_state.config_token = token
    st.session_state.queued_config = config
    st.rerun()


def _config_download() -> None:
    text = st.session_state.get("live_config_text")
    if not text:
        return
    with st.sidebar:
        st.download_button(
            "Download project_rules_config.json",
            data=text.encode("utf-8"),
            file_name="project_rules_config.json",
            mime="application/json",
        )


def _schematic_upload() -> None:
    if st.session_state.get("assistant_summary"):
        st.caption(st.session_state.assistant_summary)
    netlist = st.file_uploader("Netlist (.NET, Protel)", type=["net", "txt"])
    bom = st.file_uploader("BOM (.CSV)", type=["csv"])
    if st.session_state.get("netlist_text") or st.session_state.get("bom_text"):
        st.caption("The last netlist and BOM text are kept for this browser session.")
    populate = st.button("Auto-populate from Netlist")
    analyze = st.button("Analyze schematic")
    if populate or analyze:
        if netlist is None and bom is None:
            st.session_state.assistant_summary = "Upload a Protel netlist or a BOM first."
            st.rerun()
        net_text = netlist.getvalue().decode("utf-8", errors="replace") if netlist else ""
        bom_text = bom.getvalue().decode("utf-8", errors="replace") if bom else ""
        st.session_state.netlist_text = net_text
        st.session_state.bom_text = bom_text
        found = analyze_schematic(net_text, bom_text)
        _remember_design(found.document)
        st.session_state.form_version += 1
        st.session_state.assistant_summary = found.summary
        if found.needs_impedance_target:
            st.session_state.calc_error = (
                "DDR or PCIe was found. Enter target_diff_ohm, then calculate."
            )
            st.session_state.ruleset = None
            st.session_state.decisions = []
        else:
            try:
                _calculate(found.document)
            except (DesignInputError, ValueError) as exc:
                st.session_state.calc_error = str(exc)
                st.session_state.ruleset = None
                st.session_state.decisions = []
        st.rerun()


def _update_knowledge_index(force: bool = False) -> None:
    folder = ROOT / "knowledge_base"
    folder.mkdir(parents=True, exist_ok=True)
    for item in st.session_state.get("knowledge_uploads") or []:
        name = Path(item.name).name
        if Path(name).suffix.lower() in {".pdf", ".md", ".txt"}:
            (folder / name).write_bytes(item.getvalue())
    try:
        report = KnowledgeBase(folder, ROOT / "chroma_db").update_index(
            st.session_state.get("gemini_api_key", ""),
            force=force,
            on_status=_knowledge_notice,
        )
    except KnowledgeError as exc:
        st.session_state.knowledge_status = str(exc)
        return
    chosen = [name for name in report.indexed if name.lower() != "readme.txt"]
    if chosen:
        st.session_state.active_document = chosen[-1]
    if report.skipped and not report.indexed:
        names = ", ".join(report.skipped)
        st.session_state.knowledge_status = (
            f"Already up to date: {names}. Use Force re-index to embed these files again."
        )
    else:
        st.session_state.knowledge_status = report.summary()


def _stackup_bytes(ruleset) -> bytes:
    document = st.session_state.get("design") or {}
    try:
        design = parse_design(document)
        preset = default_stackup_preset(
            design.manufacturer,
            ruleset.stackup.layer_count if ruleset.stackup else 0,
        )
    except (DesignInputError, ValueError):
        preset = None
    if ruleset.stackup is None:
        return b""
    return render_stackupx(ruleset.stackup, preset).encode("utf-8")


def _dfm_panel() -> None:
    ruleset = st.session_state.get("ruleset")
    document = st.session_state.get("design")
    if ruleset is None or not document:
        st.info("DFM notes appear after a calculation.")
        return
    try:
        design = parse_design(document)
    except (DesignInputError, ValueError):
        st.info("DFM notes appear after a calculation.")
        return
    warnings = analyze_dfm(
        design,
        EngineResult(ruleset=ruleset, decisions=st.session_state.get("decisions") or []),
    )
    if not warnings:
        st.success("No DFM notes for this result.")
        return
    for item in warnings:
        body = f"**{item.severity}: {item.title}**\n\n{item.impact}\n\n{item.recommendation}"
        if item.severity == "Critical":
            st.error(body)
        elif item.severity == "Warning":
            st.warning(body)
        else:
            st.info(body)


def _playbook_panel() -> None:
    guide = _guide_text()
    if not guide:
        st.info("The routing guide appears after a calculation.")
        return
    for index, block in enumerate(guide.split("## ")[1:]):
        title, _, detail = block.partition("\n\n")
        st.checkbox(title.strip(), key=f"guide-{st.session_state.get('calc_id', 0)}-{index}")
        st.caption(detail.strip())


def _guide_text() -> str:
    ruleset = st.session_state.get("ruleset")
    document = st.session_state.get("design")
    if ruleset is None or not document:
        return ""
    try:
        design = parse_design(document)
    except (DesignInputError, ValueError):
        return ""
    result = EngineResult(ruleset=ruleset, decisions=st.session_state.get("decisions") or [])
    return build_playbook(design, result).markdown()


def _chat_panel() -> None:
    st.caption("Changes go through the design input and the existing rule engine.")
    history = st.session_state.setdefault("chat", [])
    for item in history:
        with st.chat_message(item["role"]):
            st.markdown(item["content"])
            citations = item.get("citations") or []
            if citations:
                with st.expander("Sources"):
                    for line in citations:
                        st.write(line)
    message = st.text_area("Message", key="chat_message", height=100)
    mode = st.selectbox("Mode", ["Update the design", "Ask a question"], key="chat_mode")
    key_ready = bool((st.session_state.get("gemini_api_key") or "").strip())
    if not key_ready:
        st.info("Enter a GEMINI_API_KEY to ask questions or update the design from chat.")
    if st.button("Send", key="chat_send", disabled=not key_ready) and message.strip():
        history.append({"role": "user", "content": message.strip()})
        try:
            reply = _assistant_reply(message.strip(), mode)
        except (CopilotError, DesignInputError, ValueError) as exc:
            reply = str(exc)
        history.append(
            {
                "role": "assistant",
                "content": reply,
                "citations": st.session_state.pop("last_citations", []),
            }
        )
        st.session_state.clear_chat_message = True
        st.rerun()


def _active_document_name(message: str = "") -> str:
    folder = ROOT / "knowledge_base"
    files = [
        path
        for path in folder.glob("*")
        if path.is_file() and path.suffix.lower() in {".pdf", ".md", ".txt"} and path.name.lower() != "readme.txt"
    ]
    if not files:
        return ""
    text = message.lower()
    for path in files:
        words = re.findall(r"[a-z0-9]{4,}", path.stem.lower().replace("_", " ").replace("-", " "))
        if any(word in text for word in words):
            return path.name
    selected = st.session_state.get("active_document")
    if selected and any(path.name == selected for path in files):
        return selected
    newest = max(files, key=lambda path: path.stat().st_mtime)
    return newest.name


def _knowledge_text(message: str, api_key: str) -> tuple[str, list[str]]:
    terms = _design_terms(st.session_state.get("design") or {})
    try:
        passages = KnowledgeBase(ROOT / "knowledge_base", ROOT / "chroma_db").search(
            message,
            api_key,
            limit=6,
            design_terms=terms,
        )
    except KnowledgeError:
        passages = []
    if passages:
        citations = []
        for item in passages:
            line = f"[Source: {item.source}, Page: {item.page}]"
            if line not in citations:
                citations.append(line)
        return format_passages(passages), citations
    name = _active_document_name(message)
    excerpt = document_excerpt(ROOT / "knowledge_base", name) if name else ""
    citations = [line for line in excerpt.splitlines() if line.startswith("[Source:")]
    return excerpt, citations


def _design_terms(document: dict) -> list[str]:
    terms: list[str] = []
    for row in document.get("voltages") or []:
        name = str(row.get("name") or "").strip()
        if name and name not in terms:
            terms.append(name)
    for row in document.get("currents") or []:
        name = str(row.get("net_class") or "").strip()
        if name and name not in terms:
            terms.append(name)
    return terms[:8]


def _indexed_documents() -> None:
    try:
        rows = KnowledgeBase(ROOT / "knowledge_base", ROOT / "chroma_db").inventory()
    except (KnowledgeError, OSError):
        return
    if not rows:
        st.caption("No documents are indexed.")
        return
    st.caption("Indexed documents")
    for name, count in rows:
        st.caption(f"{name} — {count} passages")


def _knowledge_notice(message: str) -> None:
    st.session_state.knowledge_status = message
    st.warning(message)


def _clear_knowledge_index() -> None:
    try:
        KnowledgeBase(ROOT / "knowledge_base", ROOT / "chroma_db").clear_index()
    except (KnowledgeError, OSError) as exc:
        st.session_state.knowledge_status = str(exc)
        return
    st.session_state.active_document = ""
    st.session_state.knowledge_status = "Index cleared."


def _assistant_reply(message: str, mode: str) -> str:
    key = st.session_state.get("gemini_api_key", "")
    document = st.session_state.get("design") or {}
    if mode == "Ask a question":
        if st.session_state.get("ruleset") is None:
            raise CopilotError("Calculate a design before asking about it.")
        result = EngineResult(
            ruleset=st.session_state.ruleset,
            decisions=st.session_state.get("decisions") or [],
        )
        knowledge, citations = _knowledge_text(message, key)
        st.session_state.last_citations = citations
        return explain_design(document, result, message, key, knowledge)
    knowledge, citations = _knowledge_text(message, key)
    st.session_state.last_citations = citations
    before = EngineResult(
        ruleset=st.session_state.ruleset,
        decisions=st.session_state.get("decisions") or [],
    ) if st.session_state.get("ruleset") is not None else None
    revised = update_design(document, message, key, knowledge)
    _queue_design(revised)
    _calculate(revised)
    if before is None:
        return "The design input was updated and the engine ran."
    after = EngineResult(ruleset=st.session_state.ruleset, decisions=st.session_state.decisions)
    return describe_changes(before, after, document, revised)


if __name__ == "__main__":
    main()
