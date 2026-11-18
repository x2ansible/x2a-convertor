"""Render the canonical Parameters and Options section from resolved `ScriptParameters`."""

import re
from dataclasses import dataclass
from html import escape
from typing import ClassVar, Self

from src.inputs.bmc.consts import ExportField, FieldValue, KeyPrefix, ObjectClass
from src.inputs.bmc.export import BladeLogicExport
from src.inputs.bmc.graph import ExecutionGraph
from src.inputs.bmc.objects import ExportObject
from src.inputs.bmc.parameters import (
    DefinitionGroup,
    JobScriptInputs,
    OptionGroup,
    ParameterInput,
    ScriptParameters,
)
from src.inputs.bmc.values import RecordedValue


@dataclass(frozen=True)
class SectionRenderer:
    """Markdown for one export."""

    graph: ExecutionGraph

    VALUE_PHRASES: ClassVar[dict[str, str]] = {
        RecordedValue.ABSENT: "field not present",
        RecordedValue.EMPTY: "field is empty",
        RecordedValue.SECRET: "value recorded but withheld (name suggests a secret)",
    }
    OPTION_LABELS: ClassVar[dict[str, str]] = {
        RecordedValue.EMPTY: "Value field is empty",
        RecordedValue.ABSENT: "No value field in the record",
    }
    SKIP_SETTINGS: ClassVar[dict[tuple[str, str], str]] = {
        (
            FieldValue.FALSE,
            FieldValue.FALSE,
        ): "Neither flag nor value is marked to be skipped",
        (FieldValue.FALSE, FieldValue.TRUE): "Only the value is marked to be skipped",
        (FieldValue.TRUE, FieldValue.FALSE): "Only the flag is marked to be skipped",
        (
            FieldValue.TRUE,
            FieldValue.TRUE,
        ): "Both the flag and the value are marked to be skipped",
    }
    SKIP_LABELS: ClassVar[dict[str, str]] = {
        FieldValue.FALSE: "not marked to skip",
        FieldValue.TRUE: "marked to skip",
        RecordedValue.ABSENT: "not recorded",
        RecordedValue.EMPTY: "field is empty",
    }

    @staticmethod
    def cell(value: str) -> str:
        return (
            escape(value)
            .replace("\\", "\\\\")
            .replace("|", "\\|")
            .replace("\n", " ")
            .replace("\r", " ")
        )

    @classmethod
    def field_text(cls, obj: ExportObject, key: str) -> str:
        """A structural field (ID, name, flag), never a recorded default/override/option value."""
        if key not in obj.fields:
            return RecordedValue.ABSENT
        if not obj.fields[key]:
            return RecordedValue.EMPTY
        return cls.cell(obj.fields[key])

    @classmethod
    def owner(cls, obj: ExportObject, prefix: KeyPrefix) -> str:
        return f"{prefix} {cls.owner_version(obj, prefix)}"

    @classmethod
    def owner_version(cls, obj: ExportObject, prefix: KeyPrefix) -> str:
        return f"{cls.field_text(obj, prefix.id_field)} v{cls.field_text(obj, prefix.version_field)}"

    @staticmethod
    def table(headers: list[str], rows: list[list[str]]) -> str:
        return "\n".join(
            "| " + " | ".join(row) + " |"
            for row in [headers, ["---"] * len(headers), *rows]
        )

    def value_phrase(self, state: str) -> str:
        return self.VALUE_PHRASES.get(state, state)

    def render(self, params: ScriptParameters) -> str:
        sections = [
            *self.definition_tables(params.definitions),
            self.runtime_settings(params.job_inputs),
            *self.job_options(params.job_options),
            *self.depot_options(params.depot_options),
        ]
        if not params.definitions:
            sections.insert(0, "No NSH parameter definitions evidenced.")
        return "\n\n".join([InputSpecification.HEADING, *sections])

    def definition_tables(self, groups: list[DefinitionGroup]) -> list[str]:
        sections = []
        for group in groups:
            location = (
                self.cell(self.graph.locations(group.depot))
                if group.depot
                else "unresolved depot"
            )
            title = f"{self.owner(group.first, KeyPrefix.DEPOT_OBJECT)} — {location}"
            sections.append(
                f"### {title}\n\n{self.definition_table(group.definitions)}"
            )
        return sections

    def definition_table(self, items: list[ExportObject]) -> str:
        fields = (
            ExportField.NSH_PARAMETER_ID,
            ExportField.PARAMETER_NAME,
            ExportField.NSH_INDEX,
            ExportField.COMMAND_ARGUMENT,
            ExportField.PARAMETER_FLAGS,
        )
        rows = [
            [
                self.cell(obj.oid),
                *(self.field_text(obj, k) for k in fields),
                self.default_cell(obj),
            ]
            for obj in items
        ]
        return self.table(
            [
                "Definition",
                "Parameter ID",
                "XML name",
                "Index",
                "Command argument",
                "Flags (raw)",
                "Default",
            ],
            rows,
        )

    def default_cell(self, definition: ExportObject) -> str:
        state = RecordedValue.state(
            definition,
            ExportField.DEFAULT_VALUE,
            definition.fields.get(ExportField.PARAMETER_NAME),
        )
        return state.replace("|", "\\|") if RecordedValue.is_literal(state) else state

    @classmethod
    def skip_setting(cls, record: ExportObject) -> str:
        flag, value = (
            cls.field_text(record, k)
            for k in (ExportField.SKIP_FLAG, ExportField.SKIP_VALUE)
        )
        if (flag, value) in cls.SKIP_SETTINGS:
            return cls.SKIP_SETTINGS[flag, value]
        labels = cls.SKIP_LABELS
        return f"Skip settings: flag — {labels.get(flag, flag)}; value — {labels.get(value, value)}"

    def runtime_fact(self, record: ExportObject, name: str | None = None) -> str:
        """Facts for one runtime record; `name` is the parameter it configures, if resolved."""
        is_override = record.kind == ObjectClass.JOB_NSH_PARAMETER_VALUE
        facts = []
        if is_override or ExportField.VALUE in record.fields:
            label = "Override" if is_override else "Value field on the skip record"
            state = RecordedValue.state(record, ExportField.VALUE, name)
            facts.append(f"{label}: {self.value_phrase(state)}")
        if (
            not is_override
            or {ExportField.SKIP_FLAG, ExportField.SKIP_VALUE} & record.fields.keys()
        ):
            facts.append(self.skip_setting(record))
        return f"{'; '.join(facts)} ({self.cell(record.oid)})."

    def runtime_input(self, item: ParameterInput) -> str:
        param_id = self.field_text(item.first, ExportField.NSH_PARAMETER_ID)
        label = f"**Parameter {param_id}** (definition unresolved)"
        name = None
        if definition := item.definition:
            name = definition.fields.get(ExportField.PARAMETER_NAME)
            ref = f"definition {self.cell(definition.oid)}"
            label = (
                f"**{self.cell(name)}** (parameter {param_id}, {ref})"
                if name
                else f"**Parameter {param_id}** ({ref})"
            )
        facts = " ".join(self.runtime_fact(r, name) for r in item.records)
        return f"- {label}: {facts}"

    def runtime_settings(self, jobs: list[JobScriptInputs]) -> str:
        if not jobs:
            return "No job-level script overrides or skip settings are recorded in this export."
        sections = [
            "### How each job configures its script inputs",
            "These settings come from `blexport.xml`, not a run log. Confirm the effective arguments and any withheld values with the job owner before configuring them in Ansible.",
        ]
        tree = self.graph.job_tree
        for job in sorted(jobs, key=lambda j: tree.order(j.job.oid if j.job else None)):
            first = job.first
            title = f"Job {self.owner_version(first, KeyPrefix.JOB)}"
            if job.job and (name := job.job.fields.get(ExportField.NAME)):
                title += f" ({self.cell(name)})"
            sections.append(
                f"#### {title} — script depot {self.owner_version(first, KeyPrefix.DEPOT_OBJECT)}"
            )
            sections.extend(self.job_position(job.job))
            sections.append("\n".join(self.runtime_input(item) for item in job.inputs))
        return "\n\n".join(sections)

    def job_position(self, job: ExportObject | None) -> list[str]:
        """Where the job sits in the job tree, so a member job is never read as the entry.

        Empty when the export has no batch membership: there is no tree to place it in.
        """
        tree = self.graph.job_tree
        if not tree.has_members:
            return []
        paths = tree.positions(job.oid) if job else []
        if not paths:
            reason = (
                "job version unresolved"
                if job is None
                else "not reached through batch membership"
            )
            return [f"Position in the job tree: {reason}."]
        if len(paths) == 1:
            return [f"Position in the job tree: {self.cell(paths[0])}."]
        return [
            "Positions in the job tree:\n"
            + "\n".join(f"- {self.cell(path)}" for path in paths)
        ]

    def option_groups(
        self, groups: list[OptionGroup], label: str, prefix: KeyPrefix
    ) -> list[str]:
        sections = []
        if prefix == KeyPrefix.JOB:
            tree = self.graph.job_tree
            groups = sorted(
                groups, key=lambda g: tree.order(g.owner.oid if g.owner else None)
            )
        for group in groups:
            first = group.first
            owner = f"{self.field_text(first, prefix.id_field)}, version {self.field_text(first, prefix.version_field)}"
            title = f"{label} {owner}"
            if group.owner and (name := group.owner.fields.get(ExportField.NAME)):
                title = f"{self.cell(name)} ({label.lower()} {owner}; {self.cell(group.owner.oid)})"
            position = self.job_position(group.owner) if prefix == KeyPrefix.JOB else []
            sections.extend(
                [f"#### {title}", *position, self.option_values(group.records)]
            )
        return sections

    def option_values(self, records: list[ExportObject]) -> str:
        groups: dict[str, list[str]] = {}
        for record in records:
            state = RecordedValue.state(record, ExportField.OPTION_VALUE)
            option = self.field_text(record, ExportField.OPTION_ID)
            if not record.fields.get(ExportField.OPTION_ID):
                option = f"option ID {option}"
            ref = f"{option} ({self.cell(record.oid)})"
            if RecordedValue.is_literal(state):
                ref, state = f"{option} = {state} ({self.cell(record.oid)})", "recorded"
            groups.setdefault(state, []).append(ref)
        labels = self.OPTION_LABELS | {"recorded": "Value recorded"}
        return "\n".join(
            f"- {labels[k]}: {', '.join(refs)}." for k, refs in groups.items()
        )

    def job_options(self, groups: list[OptionGroup]) -> list[str]:
        if not groups:
            return []
        return [
            "### Job options",
            "These settings belong to the job, not to its script inputs. Each option ID is followed by its record in `blexport.xml`. Before carrying a setting over, confirm what it controls and whether the replacement needs it; the ID alone does not tell you.",
            *self.option_groups(groups, "Job", KeyPrefix.JOB),
        ]

    def depot_options(self, groups: list[OptionGroup]) -> list[str]:
        if not groups:
            return []
        return [
            "### Depot options",
            "These settings are saved with the item stored in BladeLogic (such as a script or package). They are not job settings or script arguments. The reference beside each option ID identifies its record in `blexport.xml`. Before migrating an option, confirm what it controls for this item; the number alone does not say.",
            *self.option_groups(groups, "Depot item", KeyPrefix.DEPOT_OBJECT),
        ]


@dataclass(frozen=True)
class InputSpecification:
    markdown: str

    HEADING: ClassVar[str] = "## Parameters and Options"
    SECTION: ClassVar[re.Pattern[str]] = re.compile(
        r"^## Parameters and Options[ \t]*\n.*?(?=^## (?!#)|\Z)", re.M | re.S | re.I
    )

    @classmethod
    def from_export(cls, export: BladeLogicExport) -> Self:
        return cls(SectionRenderer(export.graph).render(export.parameters))

    def compose(self, narrative: str) -> str:
        body = self.SECTION.sub("", narrative.strip() + "\n")
        return "\n\n".join(part for part in (body.strip(), self.markdown) if part)

    def matches(self, report: str) -> bool:
        return [s.strip() for s in self.SECTION.findall(report + "\n")] == [
            self.markdown
        ]
