# Deterministic PCB Constraint Engine & Power Electronics DRC Cockpit

An engineering-grade **pre-layout constraint generator, stackup advisor, and citation-backed RAG assistant** designed to bridge the gap between schematic intent and machine-readable EDA design rules (Altium Designer, KiCad, and automated placement/routing pipelines).

---

## Core Architecture & Engineering Philosophy

Unlike general-purpose AI wrappers, this platform enforces a strict separation between **deterministic physics/standards** and **LLM-assisted documentation**:

1. **Zero-Hallucination Rule Engine Probability (`src/pcb_automation/engine/`):**
   - **Clearance & Creepage:** Evaluates functional spacing per **IPC-2221C Table 6-1 (B2)** and compares Mains-to-SELV boundaries against **IEC 62368-1** (Pollution Degree 2, Overvoltage Category II) without conflating functional gaps with shock-protection distances.
   - **Thermal & Current Capacity:** Calculates outer/inner trace widths per **IPC-2221 Section 6.2**, flagging traces exceeding practical inner-layer routing limits (`> 2.5 mm`) or chart boundaries (`> 400 mil`).
   - **Controlled Impedance:** Computes differential pair geometry per **IPC-2141A** anchored strictly to published manufacturer stackup presets (e.g., JLCPCB `JLC04161H-7628`).
2. **Power Electronics Loop & Stray Inductance Constraints (`src/pcb_automation/advisor/loop_constraints.py`):**
   - Token-aware netlist scanning automatically isolates **Power Commutation Loops** (`DC_LINK`, `PGND`, `SW_NODE`) and **Gate Drive Loops** (`GATE`, `HO/LO`, `KELVIN_SRC`).
   - Enforces layout targets (`< 10–15 nH` Si / `< 5 nH` GaN-SiC, `< 20 mm` gate trace length), adjacent Layer-2 return planes for magnetic flux cancellation, and `dv/dt` keep-out boundaries over sensitive logic nets.
3. **Direct EDA & Auto-Router Exports (`src/pcb_automation/export/` & `scripting/`):**
   - **Altium Designer:** Generates `.RUL` rule files alongside an auto-generated **DelphiScript (`CreatePcbClasses`)** to instantiate Net, Differential Pair, and Layer classes automatically.
   - **KiCad 7/8:** Exports native S-expression `.kicad_dru` files including clearance, width, and loop length constraints.
   - **Machine-Readable JSON:** Exports structured `router_constraints.json` ready for external placement/routing optimization solvers.
   - **Design Review Sign-off:** Produces auditable `DESIGN_REVIEW.md` and `DESIGN_REVIEW.pdf` reports with pre/post-layout checklists and designer-approved deviation logs.
4. **Multi-Document Citation-Backed Team RAG (`src/pcb_automation/rag/`):**
   - Hybrid semantic (`gemini-embedding-001`) + keyword retrieval with source diversity across uploaded hardware design standards and semiconductor application notes, providing mandatory `[Source, Page]` citations.
   - The netlist parser, rule engine, and EDA exporters operate **100% offline** without requiring an API key.

---

## Repository Structure

```text
pcb-constraint-engine/
├── app.py                      # Streamlit EDA Design Cockpit entry point
├── pyproject.toml              # Package metadata and build configuration
├── requirements.txt            # Python dependencies
├── schemas/                    # JSON schemas for design inputs and rulesets
├── examples/                   # Sample Protel .NET netlists, CSV BOMs, and DelphiScripts
├── knowledge_base/             # Reference design standards & application notes
├── src/pcb_automation/
│   ├── engine/                 # IPC-2221C, IPC-2141A, stackup, and vendor rules
│   ├── advisor/                # IEC 62368-1, DFM analyzer, and stray inductance loop rules
│   ├── export/                 # KiCad .kicad_dru, Altium summary, and MD/PDF report generators
│   ├── scripting/              # Altium DelphiScript class generator
│   ├── governance/             # Company presets, project config JSON, and deviation tracking
│   ├── parser/                 # Protel .NET and BOM CSV schematic parser
│   ├── rag/                    # Multi-document hybrid retrieval engine
│   └── ui/                     # Modular Streamlit cockpit components & SVG stackup renderer
└── tests/                      # Deterministic unit and integration test suite
```

---

## Quick Start

```bash
# 1. Clone the repository
git clone https://github.com/jasminyum/pcb-constraint-engine.git
cd pcb-constraint-engine

# 2. Install dependencies and package
pip install -r requirements.txt
pip install -e .

# 3. Run the deterministic test suite
pytest

# 4. Launch the EDA Design Cockpit
streamlit run app.py
```

---

## Built-in Power Electronics Demo Preset

Click **`Load Demo Preset: 400V/3kW Half-Bridge Power Converter`** in the top header to immediately populate a high-voltage converter profile (`400V DC Link`, `15A Switching Node`, `15V Gate Drive`, `3.3V Logic`) and inspect the generated 4-layer stackup, switching/gate loop constraints, and `.kicad_dru` / `.RUL` outputs.
