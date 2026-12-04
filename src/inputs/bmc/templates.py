"""What a job's template collects and evaluates, read from the template's own records.

Template-based jobs (discovery, compliance, snapshot, audit) run no depot script: the
template's extended objects name the command that gathers data on a target, its parts
name the asset paths it reads, and its compliance rules state the condition checked.
These are configuration, not run results.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Self

from src.inputs.bmc.consts import ExportField, KeyPrefix, ObjectClass
from src.inputs.bmc.index import ObjectIndex
from src.inputs.bmc.objects import ExportObject
from src.inputs.bmc.values import RecordedValue

if TYPE_CHECKING:
    from src.inputs.bmc.graph import ExecutionGraph


class TemplateText:
    """Free-text template fields, capped so one rule cannot flood a prompt."""

    MAX_LENGTH: ClassVar[int] = 2000

    @classmethod
    def of(cls, obj: ExportObject, field: str) -> str:
        text = obj.fields.get(field, "").strip()
        if len(text) <= cls.MAX_LENGTH:
            return text
        return f"{text[: cls.MAX_LENGTH]}... (+{len(text) - cls.MAX_LENGTH} chars)"

    @staticmethod
    def flags(obj: ExportObject, *names: str) -> str:
        return ", ".join(f"{n}={obj.fields[n]}" for n in names if n in obj.fields)


@dataclass(frozen=True)
class RuleMember:
    """One SComplianceRuleGroupRule and the versioned rule it resolves to."""

    link: ExportObject
    rule: ExportObject | None

    def sequence(self) -> tuple[bool, int, str]:
        seq = self.link.fields.get(ExportField.SEQUENCE_ID, "")
        numeric = seq.isascii() and seq.isdigit()
        return (not numeric, int(seq) if numeric else 0, self.link.oid)

    def heading(self) -> str:
        seq = self.link.fields.get(ExportField.SEQUENCE_ID) or "?"
        if self.rule is None:
            return f"rule {seq}: unresolved (membership {self.link.oid})"
        name = self.rule.fields.get(ExportField.NAME, "")
        flags = TemplateText.flags(
            self.rule, ExportField.COMMENTED_OUT, ExportField.AUTO_REPAIR
        )
        refs = "; ".join(filter(None, [f"{self.rule.oid} via {self.link.oid}", flags]))
        return f"rule {seq}: {name} ({refs})"


@dataclass(frozen=True)
class TemplateContent:
    template: ExportObject
    extended_objects: list[ExportObject]
    parts: list[ExportObject]
    rules: list[RuleMember]

    @classmethod
    def from_index(cls, index: ObjectIndex, template: ExportObject) -> Self:
        key = template.key(KeyPrefix.TEMPLATE)
        parts = index.owned(key, KeyPrefix.TEMPLATE, ObjectClass.TEMPLATE_PART)
        members = index.owned(
            template.key(KeyPrefix.CR_GROUP),
            KeyPrefix.CR_GROUP,
            ObjectClass.COMPLIANCE_RULE_GROUP_RULE,
        )
        rules = [
            RuleMember(
                link,
                ObjectIndex.unique(
                    index.owned(
                        link.key(KeyPrefix.COMPLIANCE_RULE),
                        KeyPrefix.COMPLIANCE_RULE,
                        ObjectClass.COMPLIANCE_RULE,
                    )
                ),
            )
            for link in members
        ]
        return cls(
            template,
            index.owned(key, KeyPrefix.TEMPLATE, ObjectClass.EXTENDED_OBJECT_CLASS),
            sorted(parts, key=lambda p: p.fields.get(ExportField.TEMPLATE_PART_ID, "")),
            sorted(rules, key=RuleMember.sequence),
        )

    def title(self) -> str:
        name = self.template.fields.get(ExportField.NAME, "")
        return f"Template {name} ({self.template.oid})"

    def extended_object(self, obj: ExportObject) -> str:
        flags = TemplateText.flags(obj, ExportField.REMOTE_EXECUTE, ExportField.OS_ID)
        name = obj.fields.get(ExportField.NAME, "")
        return f"extended object {name} ({obj.oid}): command {RecordedValue.literal(TemplateText.of(obj, ExportField.EXEC_SCRIPT))} ({flags})"

    def part(self, obj: ExportObject) -> str:
        path = RecordedValue.literal(TemplateText.of(obj, ExportField.ASSET_PATH))
        return f"part {obj.fields.get(ExportField.TEMPLATE_PART_ID, '?')} ({obj.oid}): asset path {path} ({TemplateText.flags(obj, ExportField.RECURSE)})"

    def format_lines(self) -> list[str]:
        """Plain text for prompts; rule strings keep their line breaks, indented."""
        description = TemplateText.of(self.template, ExportField.DESCRIPTION)
        lines = [f"- {self.title()}" + (f": {description}" if description else "")]
        lines.extend(f"  - {self.extended_object(o)}" for o in self.extended_objects)
        lines.extend(f"  - {self.part(p)}" for p in self.parts)
        for member in self.rules:
            lines.append(f"  - {member.heading()}")
            text = (
                TemplateText.of(member.rule, ExportField.RULE_STRING)
                if member.rule
                else ""
            )
            lines.extend(f"      {line}" for line in text.splitlines())
        return lines

    def format_markdown(self) -> str:
        description = TemplateText.of(self.template, ExportField.DESCRIPTION)
        items = [f"- {self.extended_object(o)}" for o in self.extended_objects]
        items.extend(f"- {self.part(p)}" for p in self.parts)
        blocks = ["\n".join(items)] if items else []
        for member in self.rules:
            text = (
                TemplateText.of(member.rule, ExportField.RULE_STRING)
                if member.rule
                else ""
            )
            body = f"\n\n```text\n{text.replace('```', "'''")}\n```" if text else ""
            blocks.append(f"- {member.heading()}{body}")
        header = f"### {self.title()}" + (
            f"\n\nDescription: {RecordedValue.literal(description)}"
            if description
            else ""
        )
        return "\n\n".join([header, *blocks])


@dataclass(frozen=True)
class TemplateCatalog:
    """Templates bound to jobs in this export, in job tree order."""

    templates: tuple[TemplateContent, ...]

    @classmethod
    def from_graph(cls, graph: "ExecutionGraph") -> Self:
        tree = graph.job_tree
        bindings = sorted(graph.template_bindings, key=lambda b: tree.order(b.job.oid))
        unique = {b.template.oid: b.template for b in bindings}
        return cls(
            tuple(TemplateContent.from_index(graph.index, t) for t in unique.values())
        )

    def format_lines(self) -> list[str]:
        return [line for t in self.templates for line in t.format_lines()]

    def format_section(self) -> str:
        intro = (
            "What each template bound to a job gathers and evaluates, from "
            "`blexport.xml`. Extended object commands gather the data the template "
            "reads (`remoteExecute` records where); compliance rules state the "
            "condition checked against it. These jobs are configured with a template, "
            "not a depot script, so a missing depot binding is not a missing script."
        )
        return "\n\n".join([intro, *(t.format_markdown() for t in self.templates)])
