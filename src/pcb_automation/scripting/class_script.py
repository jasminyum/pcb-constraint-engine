"""Generate the Altium DelphiScript that creates classes named by a .RUL file.

A scope such as InNetClass('Mains_HV') is valid only when that class exists
on the PCB. This module writes a script the user runs with a PCB document
focused (DXP > Run Script).

The calls are the documented PCB API:

- PCBServer.PCBClassFactoryByClassMember
- eClassMemberKind_Net and AddMemberByName for net classes
- eClassMemberKind_DifferentialPair and AddMemberByName for pair classes
- eClassMemberKind_Layer and AddLayerMember for layer classes

Layer members use the copper order of the ruleset stackup. Index 1 is
eTopLayer, the last index is eBottomLayer, and each index between them is
eMidLayer1, eMidLayer2, and so on. Altium's signal-layer model stops at 32
copper layers (Top, 30 mid layers, Bottom).

Differential-pair objects are not created. The ruleset stores pair names,
not the positive and negative nets those objects require.
"""

from __future__ import annotations

import re
from pathlib import Path

from pcb_automation.models.schema import RuleSet

_CLASS_CALL = re.compile(
    r"In(NetClass|DifferentialPairClass|LayerClass)\('([A-Za-z][A-Za-z0-9_]*)'\)"
)
_KIND_FROM_CALL = {
    "NetClass": "net",
    "DifferentialPairClass": "diff",
    "LayerClass": "layer",
}
_KIND_TOKEN = {
    "net": "eClassMemberKind_Net",
    "diff": "eClassMemberKind_DifferentialPair",
    "layer": "eClassMemberKind_Layer",
}
_KIND_TITLE = {
    "net": "Net class",
    "diff": "Differential pair class",
    "layer": "Layer class",
}


class ScriptError(ValueError):
    """The ruleset cannot be turned into a runnable class script."""


class ClassScriptGenerator:
    """Write a DelphiScript procedure named CreatePcbClasses."""

    def generate(self, ruleset: RuleSet) -> str:
        layer_map, skipped = _layer_map(ruleset)
        classes = _collect_classes(ruleset)
        lines = _header(ruleset, skipped)
        lines.extend(_helper())
        lines.extend(_body(classes, layer_map, skipped))
        text = "\r\n".join(lines) + "\r\n"
        text.encode("ascii")
        return text

    def write(self, ruleset: RuleSet, path: str | Path) -> Path:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(self.generate(ruleset).encode("ascii"))
        return destination


def _header(ruleset: RuleSet, skipped: list[str]) -> list[str]:
    project = _ascii_text(ruleset.meta.project_name) or "untitled"
    lines = [
        "{ pcb-automation class script",
        f"  Project: {project}",
        "  Run with a PCB document focused: DXP > Run Script > CreatePcbClasses.",
        "  Creates the Net Class, Differential Pair Class and Layer Class names",
        "  used by the imported .RUL scopes.",
        "  Copper index 1 is eTopLayer, the last index is eBottomLayer,",
        "  and the indexes between them are eMidLayer1 upward.",
        "  Pair objects are not created; only the pair class and its pair names.",
        "}",
    ]
    if skipped:
        lines.append("{ Unresolved layer members: " + ", ".join(skipped) + " }")
    lines.append("")
    return lines


def _helper() -> list[str]:
    return [
        "Function EnsureClass(Board : IPCB_Board; Kind : TClassMemberKind; ClassName : String; Var WasCreated : Boolean) : IPCB_ObjectClass;",
        "Var",
        "  Iterator : IPCB_BoardIterator;",
        "  Existing : IPCB_ObjectClass;",
        "Begin",
        "  WasCreated := False;",
        "  Result := Nil;",
        "  Iterator := Board.BoardIterator_Create;",
        "  Iterator.SetState_FilterAll;",
        "  Iterator.AddFilter_ObjectSet(MkSet(eClassObject));",
        "  Existing := Iterator.FirstPCBObject;",
        "  While Existing <> Nil Do",
        "  Begin",
        "    If (Existing.MemberKind = Kind) And (Existing.Name = ClassName) Then",
        "    Begin",
        "      Result := Existing;",
        "      Board.BoardIterator_Destroy(Iterator);",
        "      Exit;",
        "    End;",
        "    Existing := Iterator.NextPCBObject;",
        "  End;",
        "  Board.BoardIterator_Destroy(Iterator);",
        "",
        "  PCBServer.PreProcess;",
        "  Try",
        "    Result := PCBServer.PCBClassFactoryByClassMember(Kind);",
        "    If Result = Nil Then Exit;",
        "    Result.SuperClass := False;",
        "    Result.Name := ClassName;",
        "    Board.AddPCBObject(Result);",
        "    WasCreated := True;",
        "  Finally",
        "    PCBServer.PostProcess;",
        "  End;",
        "End;",
        "",
    ]


def _body(classes: list[_ClassSpec], layer_map: dict[str, str], skipped: list[str]) -> list[str]:
    lines = [
        "Procedure CreatePcbClasses;",
        "Var",
        "  Board : IPCB_Board;",
        "  ObjClass : IPCB_ObjectClass;",
        "  WasCreated : Boolean;",
        "  CreatedCount : Integer;",
        "  UpdatedCount : Integer;",
        "Begin",
        "  Board := PCBServer.GetCurrentPCBBoard;",
        "  If Board = Nil Then",
        "  Begin",
        "    ShowMessage('Open a PCB document before running this script.');",
        "    Exit;",
        "  End;",
        "",
        "  CreatedCount := 0;",
        "  UpdatedCount := 0;",
        "",
    ]
    for spec in classes:
        lines.extend(_class_block(spec, layer_map))
    message = (
        "'PCB classes ready. Created ' + IntToStr(CreatedCount) + "
        "', existing ' + IntToStr(UpdatedCount)"
    )
    if skipped:
        message += " + '. Unresolved layers: " + ", ".join(skipped) + "'"
    else:
        message += " + '.'"
    lines.extend(
        [
            "  ShowMessage(" + message + ");",
            "End;",
            "",
        ]
    )
    return lines


def _class_block(spec: "_ClassSpec", layer_map: dict[str, str]) -> list[str]:
    title = _KIND_TITLE[spec.kind]
    token = _KIND_TOKEN[spec.kind]
    lines = [
        "  { " + title + " " + spec.name + " }",
        "  ObjClass := EnsureClass(Board, " + token + ", " + _pascal(spec.name) + ", WasCreated);",
        "  If ObjClass = Nil Then",
        "  Begin",
        "    ShowMessage('Could not create class " + spec.name + ".');",
        "    Exit;",
        "  End;",
        "  If WasCreated Then",
        "    CreatedCount := CreatedCount + 1",
        "  Else",
        "    UpdatedCount := UpdatedCount + 1;",
        "",
    ]
    member_lines = _member_lines(spec, layer_map)
    notes = [line for line in member_lines if line.startswith("{")]
    calls = [line for line in member_lines if not line.startswith("{")]
    lines.extend("  " + line for line in notes)
    if notes:
        lines.append("")
    if calls:
        lines.extend(
            [
                "  PCBServer.PreProcess;",
                "  Try",
            ]
        )
        lines.extend("    " + line for line in calls)
        lines.extend(
            [
                "  Finally",
                "    PCBServer.PostProcess;",
                "  End;",
                "",
            ]
        )
    return lines


def _member_lines(spec: "_ClassSpec", layer_map: dict[str, str]) -> list[str]:
    if spec.kind == "layer":
        lines = []
        for name in spec.members:
            constant = layer_map.get(name)
            if constant is None:
                lines.append("{ layer " + name + " is not in the stackup; member skipped }")
            else:
                lines.append("ObjClass.AddLayerMember(" + constant + ");")
        return lines
    return ["ObjClass.AddMemberByName(" + _pascal(name) + ");" for name in spec.members]


class _ClassSpec:
    def __init__(self, kind: str, name: str) -> None:
        self.kind = kind
        self.name = name
        self.members: list[str] = []


def _collect_classes(ruleset: RuleSet) -> list[_ClassSpec]:
    order: list[tuple[str, str]] = []
    specs: dict[tuple[str, str], _ClassSpec] = {}

    def ensure(kind: str, name: str) -> _ClassSpec:
        key = (kind, name)
        spec = specs.get(key)
        if spec is None:
            spec = _ClassSpec(kind, name)
            specs[key] = spec
            order.append(key)
        return spec

    def add_members(kind: str, name: str, members: list[str]) -> None:
        spec = ensure(kind, name)
        for member in members:
            if member not in spec.members:
                spec.members.append(member)

    for item in ruleset.net_classes:
        add_members("net", item.name, item.nets)
    for item in ruleset.diff_pair_classes:
        add_members("diff", item.name, item.pairs)
    for item in ruleset.layer_classes:
        add_members("layer", item.name, item.layers)
    for rule in ruleset.rules:
        for scope in (rule.scope.scope1, rule.scope.scope2):
            for match in _CLASS_CALL.finditer(scope.to_expression()):
                ensure(_KIND_FROM_CALL[match.group(1)], match.group(2))
    return [specs[key] for key in order]


def _layer_map(ruleset: RuleSet) -> tuple[dict[str, str], list[str]]:
    if ruleset.stackup is None:
        skipped = []
        for item in ruleset.layer_classes:
            skipped.extend(name for name in item.layers if name not in skipped)
        return {}, skipped
    if ruleset.stackup.layer_count > 32:
        raise ScriptError("Altium supports at most 32 copper layers.")
    mapping: dict[str, str] = {}
    for layer in ruleset.stackup.layers:
        constant = _layer_constant(layer.index, ruleset.stackup.layer_count)
        previous = mapping.get(layer.name)
        if previous is not None and previous != constant:
            raise ScriptError(f"Stackup layer name is used by more than one layer: {layer.name}")
        mapping[layer.name] = constant
    skipped: list[str] = []
    for item in ruleset.layer_classes:
        for name in item.layers:
            if name not in mapping and name not in skipped:
                skipped.append(name)
    return mapping, skipped


def _layer_constant(index: int, layer_count: int) -> str:
    if index == 1:
        return "eTopLayer"
    if index == layer_count:
        return "eBottomLayer"
    mid = index - 1
    if not 1 <= mid <= 30:
        raise ScriptError(f"Layer {index} is outside the Altium mid-layer range.")
    return f"eMidLayer{mid}"


def _pascal(value: str) -> str:
    if not value.isascii() or "'" in value:
        raise ScriptError(f"Class or member name cannot be written as a DelphiScript string: {value}")
    return "'" + value + "'"


def _ascii_text(value: str) -> str:
    cleaned = []
    for character in value:
        if character in "{}":
            continue
        if 32 <= ord(character) < 127:
            cleaned.append(character)
        else:
            cleaned.append(" ")
    return " ".join("".join(cleaned).split())
