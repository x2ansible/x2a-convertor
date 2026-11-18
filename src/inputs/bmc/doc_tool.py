"""Exact lookups in the object-info.txt and operator-info.txt research snapshot."""

import json
from functools import cache
from pathlib import Path
from typing import ClassVar, Literal

from langchain_core.tools.base import ArgsSchema
from pydantic import BaseModel

from tools.base_tool import X2ATool


class DocInput(BaseModel):
    type: Literal["object", "operator"]
    id: int


class BLExportDocTool(X2ATool):
    name: str = "blexport_doc"
    description: str = (
        "Look up research about a numeric objectTypeId (type=object) or operatorId "
        "(type=operator). Not for local O-IDs, optionId or operationId. Research "
        "is contextual guidance, not evidence that this export performs an action."
    )
    args_schema: ArgsSchema | None = DocInput
    DEBUG_LOG_ARGS: ClassVar[list[str]] = ["type", "id"]

    @staticmethod
    @cache
    def _catalog() -> dict:
        return json.loads(
            Path(__file__).with_name("blexport_docs.json").read_text(encoding="utf-8")
        )

    @classmethod
    def object_type_name(cls, type_id: str) -> str:
        return cls._catalog()["object"].get(type_id, {}).get("name", "")

    @classmethod
    def format_catalog(cls) -> str:
        catalog = cls._catalog()
        sections = []
        for kind, heading in (
            ("object", "Object types (objectTypeId)"),
            ("operator", "Operators (operatorId)"),
        ):
            entries = sorted(catalog[kind].values(), key=lambda entry: entry["id"])
            sections.append(
                "\n".join(
                    [
                        f"### {heading}",
                        "",
                        *(cls._format_entry(entry) for entry in entries),
                    ]
                )
            )
        return "\n\n".join(sections)

    @staticmethod
    def _format_entry(entry: dict) -> str:
        name = entry["name"] or "name unresolved"
        status = f" ({entry['status']})" if "status" in entry else ""
        label = f"- **{entry['id']} — {name}**{status}:"
        if example := entry.get("synthetic-example"):
            context = ", ".join(f"{k}={v}" for k, v in entry["context"].items())
            return f"{label} {context}\n  - Synthetic example: {example}"
        return f"{label} {entry['short-description']}\n  - {entry['description']}"

    def _run(self, type: str, id: int) -> str:
        entry = self._catalog()[type].get(str(id))
        if entry is None:
            return f"No research entry for {type} {id}; meaning unresolved."
        return json.dumps(entry, ensure_ascii=False)
