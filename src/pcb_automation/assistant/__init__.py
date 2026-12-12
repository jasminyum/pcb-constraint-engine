"""Natural-language updates. The model edits the design input; evaluate() sizes the rules."""

from pcb_automation.assistant.copilot import (
    CopilotError,
    api_key_from_environment,
    describe_changes,
    explain_design,
    update_design,
)

__all__ = [
    "CopilotError",
    "api_key_from_environment",
    "describe_changes",
    "explain_design",
    "update_design",
]
