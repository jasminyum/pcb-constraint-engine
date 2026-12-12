"""Routing guidance derived from an engine result. Distances stay in the engine."""

from pcb_automation.advisor.dfm_analyzer import DFMWarning, analyze_dfm
from pcb_automation.advisor.playbook import Playbook, build_playbook

__all__ = ["DFMWarning", "Playbook", "analyze_dfm", "build_playbook"]
