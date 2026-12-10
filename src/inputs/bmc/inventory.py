"""Redacted text views of an export for prompts and inspection tools."""

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar

from src.inputs.bmc.consts import ExportField, KeyPrefix, ObjectClass
from src.inputs.bmc.graph import ExecutionGraph
from src.inputs.bmc.index import ObjectIndex
from src.inputs.bmc.parameters import ScriptParameters

if TYPE_CHECKING:
    from src.inputs.bmc.export import BladeLogicExport


@dataclass(frozen=True)
class ExportInventory:
    export: "BladeLogicExport"

    RELEVANT_KINDS: ClassVar[tuple[str, ...]] = (
        "Job",
        "Parameter",
        "Schedule",
        "DepotObject",
        "FileLocation",
        "Notification",
    )
    INDEXED_SUFFIXES: ClassVar[frozenset[str]] = frozenset({".nsh", ".json", ".xml"})
    PAYLOAD_SAMPLE: ClassVar[int] = 10

    @property
    def index(self) -> ObjectIndex:
        return self.export.index

    @property
    def graph(self) -> ExecutionGraph:
        return self.export.graph

    @property
    def parameters(self) -> ScriptParameters:
        return self.export.parameters

    def entry_object(self) -> str:
        if obj := self.graph.entry():
            return f"{obj.oid} {obj.kind} {obj.fields.get(ExportField.NAME, '')}"
        return "unresolved"

    def describe_object(self, oid: str) -> str:
        obj = self.index.get(oid)
        if obj is None:
            return f"No object with ID {oid!r} in this export."
        incoming = self.index.incoming.get(oid, [])
        refs = {ref for ref, _ in obj.link_targets()} | {ref for _, ref in incoming}
        relationships = self.export.relationships
        return "\n".join(
            [
                obj.describe(),
                "Linked from: "
                + (
                    ", ".join(
                        f"{src.oid} ({src.kind}) via {ref}" for src, ref in incoming
                    )
                    or "none"
                ),
                *(
                    f"{ref} declaration: {relationships.get(ref, 'not in export')}"
                    for ref in sorted(refs)
                ),
            ]
        )

    def batch_members(self) -> list[str]:
        rows = []
        for member in self.graph.memberships:
            f = member.link.fields
            parent_key = (
                f.get(ExportField.BATCH_JOB_ID, "?"),
                f.get(ExportField.BATCH_JOB_VERSION_ID, "?"),
            )
            child_key = (
                f.get(ExportField.JOB_ID, "?"),
                f.get(ExportField.JOB_VERSION_ID, "?"),
            )
            src = member.parent.label() if member.parent else str(parent_key)
            target = (
                member.child.label() if member.child else f"unresolved job {child_key}"
            )
            note = f" ({n})" if (n := member.version_note()) else ""
            line = f"- {src} [{f.get(ExportField.SEQUENCE_ID, '?')}] → {target} via {member.link.oid}{note}"
            rows.append((parent_key, member.sequence(), line))
        return [line for _, _, line in sorted(rows)]

    def depot_bindings(self) -> list[str]:
        return [
            f"- {b.job.oid} {b.job.kind} → {b.link.oid} → {b.depot.oid} "
            f"{b.depot.fields.get(ExportField.NAME, '')}: {self.graph.locations(b.depot)}"
            for b in self.graph.depot_bindings
        ]

    def depot_inputs(self) -> list[str]:
        rows = []
        for depot in self.index.of_kind(ObjectClass.DEPOT_OBJECT):
            owned = self.index.owned(
                depot.key(KeyPrefix.DEPOT_OBJECT),
                KeyPrefix.DEPOT_OBJECT,
                ObjectClass.NSH_PARAMETER,
                ObjectClass.DEPOT_OBJECT_OPTION_VALUE,
            )
            if owned:
                ids = ", ".join(f"{obj.kind} {obj.oid}" for obj in owned)
                rows.append(f"- {depot.oid} ({self.graph.locations(depot)}): {ids}")
        return rows

    def parameter_bindings(self) -> list[str]:
        return [
            f"- Job {record.fields.get(ExportField.JOB_ID, '?')} version "
            f"{record.fields.get(ExportField.JOB_VERSION_ID, '?')}: {record.kind} {record.oid} → "
            + (
                ", ".join(
                    f"{d.oid} {d.fields.get(ExportField.PARAMETER_NAME, '')}"
                    for d in item.candidates
                )
                or "unresolved NSH parameter"
            )
            for job in self.parameters.job_inputs
            for item in job.inputs
            for record in item.records
        ]

    def artifact_summary(self) -> list[str]:
        # Packages can contain thousands of opaque blobs; inventory, don't prompt with each name.
        artifacts = self.export.artifacts
        important = [p for p in artifacts if p.suffix.lower() in self.INDEXED_SUFFIXES]
        other = [p for p in artifacts if p.suffix.lower() not in self.INDEXED_SUFFIXES]
        omitted = len(other) - self.PAYLOAD_SAMPLE
        return [
            *(str(p) for p in important),
            *(str(p) for p in other[: self.PAYLOAD_SAMPLE]),
            *([f"{omitted} additional payload files omitted"] if omitted > 0 else []),
        ]

    def format_discovery_brief(self) -> str:
        """An index for targeted tool calls, not the full inventory pinned on every turn."""
        return "\n".join(
            [*self._overview(), *self._input_owners(), *self._bindings_and_artifacts()]
        )

    def format_summary(self) -> str:
        return "\n".join(
            [
                *self._overview(),
                *self._record_inventory(),
                *self._input_owners(),
                "Parameter runtime records → definitions:",
                *(
                    self.parameter_bindings()
                    or ["No NSH runtime parameter records evidenced."]
                ),
                *self._bindings_and_artifacts(),
            ]
        )

    def _overview(self) -> list[str]:
        counts = Counter(o.kind for o in self.index.objects)
        return [
            f"Entry: {self.export.path}\nExport source_key: {self.export.source_key}",
            f"Entry object: {self.entry_object()}",
            self.export.mapping.status,
            "Object counts: "
            + ", ".join(f"{k}={v}" for k, v in sorted(counts.items())),
        ]

    def _record_inventory(self) -> list[str]:
        return [
            "Job, schedule, parameter and depot records (unlisted field values withheld):",
            *(
                obj.describe()
                for obj in self.index.objects
                if any(s in obj.kind for s in self.RELEVANT_KINDS)
            ),
        ]

    def _input_owners(self) -> list[str]:
        return [
            "Parameter and option ownership by versioned depot and path:",
            *self.depot_inputs(),
        ]

    def _bindings_and_artifacts(self) -> list[str]:
        return [
            "Versioned job/depot bindings:",
            *(self.depot_bindings() or ["No resolved job/depot bindings."]),
            "Job tree from the entry (batch membership, exported sequence):",
            *(self.graph.job_tree.format_lines() or ["Entry job unresolved."]),
            "Template content bound to jobs (configuration, not run results):",
            *(
                self.graph.template_content.format_lines()
                or ["No job/template bindings."]
            ),
            "Batch membership (exported sequence):",
            *(self.batch_members() or ["No batch membership evidenced."]),
            "Bundled files (presence does not establish execution):",
            *self.artifact_summary(),
            *self.export.packages,
        ]
