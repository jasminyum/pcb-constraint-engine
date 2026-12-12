"""Cockpit widgets. They display engine output and do not calculate rules."""

from __future__ import annotations

import streamlit as st

from pcb_automation.engine.rule_engine import Kpi
from pcb_automation.governance.deviations import Deviation


def inject_theme() -> None:
    st.markdown(
        """
        <style>
        .stApp, .stApp p, .stApp span, .stApp label, .stApp li, .stApp td, .stApp th,
        [data-testid="stMarkdownContainer"], [data-testid="stMarkdownContainer"] p,
        [data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p,
        [data-testid="stMetricValue"], [data-testid="stMetricLabel"],
        [data-testid="stWidgetLabel"], button[data-baseweb="tab"] {
            color: #e2e8f0;
        }
        .stApp { background-color: #0f172a; }
        section[data-testid="stSidebar"] { background-color: #111827; }
        section[data-testid="stSidebar"] p, section[data-testid="stSidebar"] span,
        section[data-testid="stSidebar"] label { color: #e2e8f0; }
        .stTextInput input, .stNumberInput input, .stTextArea textarea,
        [data-baseweb="input"] input, [data-baseweb="select"] span, [data-baseweb="select"] div {
            color: #e2e8f0 !important;
            -webkit-text-fill-color: #e2e8f0 !important;
            caret-color: #e2e8f0;
        }
        div[data-testid="stAlert"], div[data-testid="stAlert"] p, div[data-testid="stAlert"] li {
            color: #f8fafc !important;
        }
        div[data-testid="stMetric"] {
            background: #1e293b;
            border: 1px solid #334155;
            border-radius: 8px;
            padding: 0.55rem 0.7rem;
        }
        div[data-testid="stMetric"] label { color: #cbd5e1 !important; }
        button[kind="primary"],
        button[kind="primary"] *,
        button[data-testid="stBaseButton-primary"],
        button[data-testid="stBaseButton-primary"] * {
            color: #042f2e !important;
            -webkit-text-fill-color: #042f2e !important;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_kpis(cards: list[Kpi]) -> None:
    columns = st.columns(4)
    for column, card in zip(columns, cards):
        column.metric(card.label, card.value)


def render_deviation_banner(items: list[Deviation]) -> None:
    if not items:
        return
    lines = "\n".join(f"- {item.message}" for item in items)
    st.error(f"**Deviation warning.** Outside the team profile or the calculated rule.\n\n{lines}")
