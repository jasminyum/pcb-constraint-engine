"""Phase 2 decision engine: stackup, IPC-2221 rules, and IPC-2141 geometry."""

from pcb_automation.engine.design_input import DesignInput, DesignInputError, load_design_input
from pcb_automation.engine.engine import Decision, EngineError, EngineResult, evaluate

__all__ = [
    "Decision",
    "DesignInput",
    "DesignInputError",
    "EngineError",
    "EngineResult",
    "evaluate",
    "load_design_input",
]
