"""Agent-facing queries over the selected export's companion import mapping."""

from typing import ClassVar

from langchain_core.tools.base import ArgsSchema
from pydantic import BaseModel, Field

from src.inputs.bmc.consts import ExportField
from src.inputs.bmc.doc_tool import BLExportDocTool
from src.inputs.bmc.evidence import BlueprintEvidence
from src.inputs.bmc.export import BladeLogicExport
from tools.base_tool import X2ATool


class MappingQuery(BaseModel):
    query: str = Field(
        default="",
        description="An export object ID or literal text (name, type, group or grammar). Empty lists mappings.",
    )
    offset: int = Field(default=0, ge=0)


class InspectMappingTool(X2ATool):
    name: str = "inspect_mapping"
    description: str = "Look up import placement or grammar translations in this export's mapping.xml. Returns human-readable rows with source locators, 20 per page. Groups are NOT execution targets."
    args_schema: ArgsSchema | None = MappingQuery
    DEBUG_LOG_ARGS: ClassVar[list[str]] = ["offset"]
    export: BladeLogicExport = Field(exclude=True, repr=False)
    # Absent for standalone CLI lookups; the blueprint run records results for the plan writer.
    evidence: BlueprintEvidence | None = Field(default=None, exclude=True, repr=False)

    def _run(self, query: str = "", offset: int = 0) -> str:
        result = self._lookup(query, offset)
        if self.evidence is not None:
            self.evidence.record_mapping(result)
        return result

    def _lookup(self, query: str, offset: int) -> str:
        obj = self.export.index.get(query)
        if obj is None:
            return self.export.mapping.lookup(query, offset)
        fields = obj.fields
        name = fields.get(ExportField.NAME, "")
        source_type = BLExportDocTool.object_type_name(
            fields.get(ExportField.OBJECT_TYPE_ID, "")
        )
        group = fields.get(ExportField.GROUP_ID, "")
        rows = self.export.mapping.placements(name, source_type, group, offset)
        return (
            f"blexport.xml {obj.oid} {obj.kind}: mapping candidates by name={name or '?'}, "
            f"type={source_type or 'unknown'}, group_id={group or 'unknown'}. "
            f"Unknown keys were not matched.\n{rows}"
        )
