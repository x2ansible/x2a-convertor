"""Handoff between export loading, XML discovery, static script analysis and plan writing."""

from dataclasses import dataclass, field, replace
from pathlib import Path

from prompts.get_prompt import get_prompt
from src.inputs.bmc.consts import ExportFile
from src.inputs.bmc.evidence import BlueprintEvidence
from src.inputs.bmc.export import BladeLogicExport
from src.inputs.bmc.nsh import AnalyzedScript
from src.inputs.bmc.specification import InputSpecification
from src.inputs.plan_header import MigrationPlanHeader
from src.types.base_state import BaseState
from src.types.document import DocumentFile
from src.types.file_analysis_state import FileAnalysisState
from src.types.telemetry import Telemetry


@dataclass(frozen=True)
class ScriptTask:
    """One script to analyze, with the discovery context for the NSH analyst."""

    path: Path
    source: Path
    focus: str
    telemetry: Telemetry | None = None

    def file_state(self) -> FileAnalysisState:
        return FileAnalysisState(
            path=str(self.source), user_message=self.focus, telemetry=self.telemetry
        )


@dataclass
class BMCState(BaseState):
    export: BladeLogicExport | None = None
    blueprint: str = ""
    evidence: BlueprintEvidence = field(default_factory=BlueprintEvidence)
    mapping_evidence: str = ""
    script_paths: list[Path] = field(default_factory=list)
    requested_scripts: dict[Path, str] = field(default_factory=dict)
    analyzed_scripts: dict[Path, AnalyzedScript] = field(default_factory=dict)
    narrative: str = ""
    plan: str = ""

    def update(self, **kwargs) -> "BMCState":
        return replace(self, **kwargs)

    def mark_failed(self, reason: str) -> "BMCState":
        return self.update(failed=True, failure_reason=reason)

    def load_export(self) -> "BMCState":
        """Read the export and the scripts its entry configures; fail the state if unreadable."""
        try:
            export = BladeLogicExport.from_path(Path(self.path))
        except BladeLogicExport.LOAD_ERRORS as exc:
            return self.mark_failed(f"Cannot read BladeLogic export {self.path}: {exc}")
        return self.update(export=export, script_paths=export.referenced_scripts())

    def require_export(self) -> BladeLogicExport:
        if self.export is None:
            raise ValueError("Export inventory required")
        return self.export

    def script_worklist(self) -> list[Path]:
        return [*self.script_paths, *self.requested_scripts]

    def script_tasks(self) -> list[ScriptTask]:
        root = self.require_export().path.parent
        return [
            ScriptTask(
                path,
                root / path,
                f"{self.blueprint}\n{self.script_context(path)}",
                self.telemetry,
            )
            for path in self.script_worklist()
        ]

    def script_context(self, path: Path) -> str:
        if reason := self.requested_scripts.get(path):
            return f"Candidate for static inspection, execution binding unresolved. Discovery question: {reason}"
        return "Path resolved from the entry via versioned manifest records."

    def format_script_evidence(self) -> str:
        return (
            "\n\n".join(
                script.format_evidence(path, self.script_context(path))
                for path, script in self.analyzed_scripts.items()
            )
            or "No referenced NSH source resolved."
        )

    def script_sections(self) -> list[str]:
        return [
            script.format_section(path, candidate=path in self.requested_scripts)
            for path, script in self.analyzed_scripts.items()
        ]

    def file_structure(self) -> str:
        export = self.require_export()
        files = []
        if export.path.name == ExportFile.MANIFEST:
            files.append("- `blexport.xml` — exported object graph.")
            if export.mapping.parsed:
                files.append(
                    "- `mapping.xml` — import placement and grammar mappings, not runtime targets."
                )
        files.extend(
            f"- `{p}` — statically analyzed NSH source." for p in self.script_paths
        )
        files.extend(
            f"- `{p}` — inspected NSH candidate; execution binding unresolved."
            for p in self.requested_scripts
        )
        files.extend(
            f"- `{p}` — package action inventory; command bodies not analyzed."
            for p in export.artifacts
            if BladeLogicExport.is_package_descriptor(p)
        )
        return "\n".join(files)

    def plan_title(self) -> str:
        export = self.require_export()
        entry = export.graph.entry()
        return (
            (entry.fields.get("name") if entry else None)
            or export.path.parent.name
            or export.path.name
        )

    def plan_evidence(self) -> dict[str, str]:
        """Everything collected so far, as variables for the plan prompt."""
        export = self.require_export()
        return {
            "document": DocumentFile(
                export.path, export.format_summary()
            ).to_document(),
            "mapping": self.mapping_evidence,
            "blueprint": self.blueprint,
            "scripts": self.format_script_evidence(),
            "requirements": self.user_message,
            "file_structure": self.file_structure(),
        }

    def render_plan(self) -> str:
        """The writer's Markdown as written, followed by the harness-owned sections."""
        export = self.require_export()
        catalog = export.graph.template_content
        document = get_prompt("bmc_plan_document").format(
            name=self.plan_title(),
            narrative=self.narrative.strip(),
            job_tree=export.graph.job_tree.format_section(),
            template_content=catalog.format_section() if catalog.templates else "",
            script_sections=self.script_sections(),
            parameters=InputSpecification.from_export(export).markdown,
        )
        return MigrationPlanHeader.prepend(self.path, document.strip())
