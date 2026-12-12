"""PCB stackup classification and Altium design-rule automation."""

from pcb_automation.engine import evaluate, load_design_input
from pcb_automation.models import RuleSet, load_ruleset
from pcb_automation.scripting import ClassScriptGenerator
from pcb_automation.serializer import RuleSerializer

__version__ = "0.4.0"
__all__ = [
    "ClassScriptGenerator",
    "RuleSerializer",
    "RuleSet",
    "evaluate",
    "load_design_input",
    "load_ruleset",
    "__version__",
]
