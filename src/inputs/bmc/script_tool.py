"""A discovery agent may request static analysis, but cannot supply a filesystem path to open."""

from typing import ClassVar

from langchain_core.tools.base import ArgsSchema
from pydantic import BaseModel, Field

from src.inputs.bmc.evidence import BlueprintEvidence
from src.inputs.bmc.export import BladeLogicExport
from tools.base_tool import X2ATool


class ScriptRequest(BaseModel):
    bundled_path: str = Field(
        description="Exact export-relative NSH path from the inventory"
    )
    object_id: str = Field(
        description="Manifest object that prompted the investigation"
    )
    reason: str = Field(
        min_length=1,
        description="What the NSH analyst should verify; do not assume execution",
    )


class RequestNshAnalysisTool(X2ATool):
    name: str = "request_nsh_analysis"
    description: str = "Add one inventoried NSH script to the static analysis handoff when its binding is unresolved but a specific XML record warrants investigation. Does not read or run a file."
    args_schema: ArgsSchema | None = ScriptRequest
    DEBUG_LOG_ARGS: ClassVar[list[str]] = ["object_id"]
    export: BladeLogicExport = Field(exclude=True, repr=False)
    evidence: BlueprintEvidence = Field(exclude=True, repr=False)

    def _run(self, bundled_path: str, object_id: str, reason: str) -> str:
        path = next(
            (p for p in self.export.scripts() if p.as_posix() == bundled_path), None
        )
        if path is None:
            return "Not an inventoried NSH path. No analysis requested."
        if self.export.index.get(object_id) is None:
            return "Unknown manifest object ID. No analysis requested."
        self.evidence.request_script(path, f"blexport.xml {object_id}: {reason}")
        return f"Queued {path} for static analysis only; no execution binding inferred."
