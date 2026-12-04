"""Describe a Network Shell script without executing it."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, BaseModel, Field, PositiveInt

from prompts.get_prompt import get_prompt
from src.inputs.input_agent import InputAgent
from src.types.document import DocumentFile
from src.types.file_analysis_state import FileAnalysisState
from src.types.telemetry import AgentMetrics


class NshDocument(DocumentFile):
    @classmethod
    def from_path(cls, file_path: str | Path) -> NshDocument:
        document = DocumentFile.from_path(file_path)
        return cls(document.path, document.content)

    def numbered(self, display_path: Path | None = None) -> DocumentFile:
        lines = (
            f"{number}: {line}"
            for number, line in enumerate(self.content.splitlines(), 1)
        )
        return DocumentFile(display_path or self.path, "\n".join(lines))


class NshStep(BaseModel):
    line: PositiveInt
    command_name: str | None = Field(
        default=None,
        description="The executable or builtin invoked; null for a plain assignment or control statement with no command.",
    )
    kind: Literal[
        "shell", "blcli", "credential", "script_call", "control", "unknown"
    ] = Field(description="Command family, not the job activity.")
    activity: Literal["query", "generate_payload", "define_job", "run_job", "other"] = (
        Field(
            validation_alias=AliasChoices("activity_label", "activity"),
            description="Classification only, never prose.",
        )
    )
    operation: str | None = None
    effect: str = Field(
        description="Required sentence explaining what the command does."
    )
    within: list[str] = Field(
        default_factory=list,
        description="Enclosing loops and branches, outermost first. Use identical labels for consecutive steps in the same block.",
    )
    condition: str | None = Field(
        default=None,
        description="Guard specific to this operation, if not already in within.",
    )
    reads: list[str]
    writes: list[str]
    script_target: str | None = None

    def explain(self) -> str:
        guard = f"When {self.condition}: " if self.condition else ""
        command = " ".join(filter(None, [self.command_name, self.operation]))
        details = [
            f"{label}: {', '.join(f'`{v}`' for v in values)}."
            for label, values in (("Reads", self.reads), ("Writes", self.writes))
            if values
        ]
        if self.script_target:
            details.append(f"Script target: `{self.script_target}`.")
        locator = f"`{command}`, L{self.line}" if command else f"L{self.line}"
        return " ".join([f"{guard}{self.effect} ({locator})", *details])


class NshInputVariable(BaseModel):
    line: PositiveInt = Field(
        description="Line where the script reads this caller input."
    )
    source: str = Field(
        description="Exact option spelling, positional expression, or environment variable name."
    )
    variable: str | None = Field(
        default=None, description="Script variable receiving this input, if named."
    )
    description: str = Field(description="What the caller supplies and how it is used.")

    def explain(self) -> str:
        binding = f" → `{self.variable}`" if self.variable else ""
        return f"- `{self.source}`{binding}: {self.description} (L{self.line})"


class NshAnalysis(BaseModel):
    input_variables: list[NshInputVariable]
    purpose: str
    steps: list[NshStep]

    def format_operations(self) -> str:
        lines = []
        previous: list[str] = []
        for step in self.steps:
            # Open only the scopes that changed. Re-entering a scope after a sibling
            # starts a new block; never reorder operations to group similar guards.
            shared = 0
            for old, new in zip(previous, step.within, strict=False):
                if old != new:
                    break
                shared += 1
            for depth, label in enumerate(step.within[shared:], shared):
                lines.append(f"{'  ' * depth}- **{label}**")
            lines.append(f"{'  ' * len(step.within)}- {step.explain()}")
            previous = step.within
        return (
            "\n".join(lines)
            or "No executable operations identified by static analysis."
        )

    def explain(self) -> str:
        inputs = "\n".join(item.explain() for item in self.input_variables)
        return "\n\n".join(
            [
                self.purpose,
                "**Caller inputs**",
                inputs or "None identified.",
                "**Operations in execution order**",
                self.format_operations(),
            ]
        )


@dataclass
class AnalyzedScript:
    source: NshDocument
    analysis: NshAnalysis

    def format_evidence(self, path: Path, context: str) -> str:
        return (
            f"### {path}\n{context}\n{self.analysis.model_dump_json(exclude_none=True)}\n"
            f"Exact numbered source:\n{self.source.numbered(path).to_document()}"
        )

    def format_section(self, path: Path, *, candidate: bool) -> str:
        label = "Unresolved NSH candidate" if candidate else "NSH script"
        caveat = (
            "Static behavior only; the export does not establish that this job invokes this script.\n\n"
            if candidate
            else ""
        )
        return f"### {label}: `{path}`\n\n{caveat}{self.analysis.explain()}"


class NshAnalysisService(InputAgent[FileAnalysisState]):
    """One instance analyzes every script, so each run's log lines carry the file path."""

    def execute(
        self, state: FileAnalysisState, metrics: AgentMetrics | None
    ) -> FileAnalysisState:
        agent_log = self._log
        self._log = agent_log.bind(file=state.path)
        try:
            self._log.info("Analyzing NSH script")
            return self._analyze(state, metrics)
        finally:
            self._log = agent_log

    def _analyze(
        self, state: FileAnalysisState, metrics: AgentMetrics | None
    ) -> FileAnalysisState:
        document = NshDocument.from_path(state.path)
        messages = [
            {
                "role": "system",
                "content": get_prompt("bmc_nsh_analysis_system").format(),
            },
            {
                "role": "user",
                "content": get_prompt("bmc_nsh_analysis_task").format(
                    document=document.numbered().to_document(), focus=state.user_message
                ),
            },
        ]
        result = self.invoke_structured(NshAnalysis, messages, metrics)

        if result is None:
            self._log.error("NSH analysis failed after all retries")
            return state.mark_failed(f"No structured NSH analysis for {state.path}")
        return state.update(result=AnalyzedScript(document, result))
