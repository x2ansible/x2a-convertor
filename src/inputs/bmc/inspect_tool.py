"""Read-only, export-scoped evidence for the BladeLogic expert."""

from typing import ClassVar

from langchain_core.tools.base import ArgsSchema
from pydantic import BaseModel, Field

from src.inputs.bmc.export import BladeLogicExport
from tools.base_tool import X2ATool


class InspectInput(BaseModel):
    object_id: str = ""
    object_class: str = ""
    object_ids: list[str] = Field(default_factory=list, max_length=12)


class InspectExportTool(X2ATool):
    name: str = "inspect_export"
    description: str = "Return the current export inventory, list IDs for one exact object_class, or inspect links for one object_id or a batch of up to 12 object_ids."
    args_schema: ArgsSchema | None = InspectInput
    DEBUG_LOG_ARGS: ClassVar[list[str]] = ["object_id", "object_class", "object_ids"]
    export: BladeLogicExport = Field(exclude=True, repr=False)

    def _run(
        self,
        object_id: str = "",
        object_class: str = "",
        object_ids: list[str] | None = None,
    ) -> str:
        if sum(map(bool, (object_class, object_id, object_ids))) > 1:
            return "Choose only one of object_class, object_id or object_ids."
        if object_ids:
            return "\n\n".join(
                self.export.describe_object(oid) for oid in dict.fromkeys(object_ids)
            )
        if object_class:
            matches = [
                obj.oid for obj in self.export.index.by_kind.get(object_class, [])
            ]
            return ", ".join(matches) or "No objects of that class in this export."
        if not object_id:
            return self.export.format_summary()
        return self.export.describe_object(object_id)
