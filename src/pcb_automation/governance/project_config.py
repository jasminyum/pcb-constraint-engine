"""Project profile file shared inside a design team.

The wrapper holds the designer, revision, and team profile. The nested
``design`` object is the engine document. A bare design document is accepted
on load so older files still open.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from pcb_automation.engine.design_input import DesignInputError

CONFIG_VERSION = "1.0.0"


class ProjectConfigError(ValueError):
    """The project profile file is not a JSON object this tool can read."""


@dataclass(frozen=True)
class ProjectConfig:
    design: dict[str, Any]
    designer: str = ""
    revision: str = ""
    team_profile: str = ""


def dump_project_config(
    design: dict[str, Any],
    *,
    designer: str = "",
    revision: str = "",
    team_profile: str = "",
) -> str:
    payload = {
        "config_version": CONFIG_VERSION,
        "designer": designer.strip(),
        "revision": revision.strip(),
        "team_profile": team_profile.strip(),
        "design": design,
    }
    return json.dumps(payload, indent=2) + "\n"


def load_project_config(text: str) -> ProjectConfig:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProjectConfigError("Project profile is not valid JSON.") from exc
    if not isinstance(payload, dict):
        raise ProjectConfigError("Project profile must be a JSON object.")
    if "design" in payload and isinstance(payload["design"], dict):
        design = payload["design"]
        designer = payload.get("designer") or ""
        revision = payload.get("revision") or ""
        profile = payload.get("team_profile") or ""
        if not all(isinstance(item, str) for item in (designer, revision, profile)):
            raise ProjectConfigError("designer, revision, and team_profile must be strings.")
        _require_design(design)
        return ProjectConfig(
            design=design,
            designer=designer.strip(),
            revision=revision.strip(),
            team_profile=profile.strip(),
        )
    if "pcb_type" in payload:
        _require_design(payload)
        return ProjectConfig(design=payload)
    raise ProjectConfigError("Project profile needs a design object.")


def _require_design(design: dict[str, Any]) -> None:
    if "pcb_type" not in design:
        raise DesignInputError("design.pcb_type is required")
