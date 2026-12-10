"""One exported record, and the redaction policy for showing it to a model."""

from dataclasses import dataclass
from typing import ClassVar, Self
from xml.etree.ElementTree import Element

from src.inputs.bmc.consts import ExportField, FieldValue, ObjectClass
from src.inputs.bmc.doc_tool import BLExportDocTool
from src.inputs.bmc.keys import VersionKey


@dataclass
class ExportObject:
    oid: str
    kind: str
    fields: dict[str, str]
    links: list[str]

    # Values safe to show; join keys are shown so the model can follow references.
    VISIBLE_FIELDS: ClassVar[frozenset[str]] = frozenset(
        {
            ExportField.NAME,
            ExportField.RELATIVE_PATH,
            ExportField.PARAMETER_NAME,
            ExportField.COMMAND_ARGUMENT,
            ExportField.PARAMETER_FLAGS,
            ExportField.NSH_INDEX,
            ExportField.INHERITED,
            ExportField.SKIP_FLAG,
            ExportField.SKIP_VALUE,
            ExportField.DELETED,
            ExportField.SEQUENCE_ID,
            ExportField.CRON_EXPRESSION,
            ExportField.TIME_ZONE,
            ExportField.SCHEDULE_TYPE,
            ExportField.START_TIME,
            ExportField.END_TIME,
            ExportField.ENABLED,
        }
    )
    JOIN_FIELDS: ClassVar[frozenset[str]] = frozenset(
        {
            ExportField.JOB_ID,
            ExportField.JOB_VERSION_ID,
            ExportField.BATCH_JOB_ID,
            ExportField.BATCH_JOB_VERSION_ID,
            ExportField.DEPOT_OBJECT_ID,
            ExportField.DEPOT_OBJECT_VERSION_ID,
            ExportField.NSH_PARAMETER_ID,
            ExportField.FILE_LOCATION_ID,
            ExportField.OPTION_ID,
            ExportField.PROPERTY_ID,
            ExportField.BL_VALUE_ID,
            ExportField.INSTANCE_VALUE_ID,
            ExportField.OBJECT_TYPE_ID,
            ExportField.GROUP_ID,
            ExportField.OPERATOR_ID,
            ExportField.TEMPLATE_ID,
            ExportField.TEMPLATE_VERSION_ID,
        }
    )
    # Never sent to a model: only whether a value was recorded. The harness prints
    # non-secret recorded values in the plan's Parameters and Options section.
    RECORDED: ClassVar[str] = "recorded; shown in Parameters and Options"
    SENSITIVE_FIELDS: ClassVar[frozenset[str]] = frozenset(
        {ExportField.VALUE, ExportField.OPTION_VALUE, ExportField.DEFAULT_VALUE}
    )

    @classmethod
    def from_element(cls, info: Element) -> Self:
        obj = info.find("{*}object")
        if obj is None:
            raise ValueError(f"Missing object in {info.get('id')}")
        fields = {
            f.attrib["name"]: f.text or ""
            for f in obj.findall("{*}field_list/{*}field")
        }
        links = [
            f"{link.get('reference')}:{link.get('object')}"
            for link in info.findall("{*}link_list/{*}link")
        ]
        return cls(info.attrib["id"], obj.attrib["class"], fields, links)

    @property
    def active(self) -> bool:
        return self.fields.get(ExportField.DELETED) != FieldValue.TRUE

    @property
    def is_job(self) -> bool:
        return (
            self.kind.endswith(ObjectClass.JOB_SUFFIX)
            and self.kind != ObjectClass.BATCH_JOB_JOB
        )

    def key(self, prefix: str) -> VersionKey | None:
        return VersionKey.read(self.fields, prefix)

    def value(self, name: str) -> str | None:
        """A join field's value, or None when it cannot establish a join."""
        value = self.fields.get(name)
        return value if VersionKey.present(value) else None

    def link_targets(self) -> list[tuple[str, str]]:
        """(reference, target object ID) for each stored link."""
        return [
            (ref, target)
            for ref, _, target in (link.partition(":") for link in self.links)
        ]

    def object_type(self) -> str:
        """Catalog name of `objectTypeId` (e.g. NSHSCRIPT, BLPACKAGE), or empty."""
        return BLExportDocTool.object_type_name(
            self.fields.get(ExportField.OBJECT_TYPE_ID, "")
        )

    def object_type_label(self) -> str:
        """The catalog type name, else the raw `objectTypeId`, else that none is recorded."""
        if name := self.object_type():
            return name
        if type_id := self.fields.get(ExportField.OBJECT_TYPE_ID):
            return f"objectTypeId {type_id}"
        return "type not recorded"

    def label(self) -> str:
        return f"{self.kind} {self.fields.get(ExportField.NAME, '')} ({self.oid})"

    def describe(self) -> str:
        shown = self.VISIBLE_FIELDS | self.JOIN_FIELDS
        values = [f"{k}={v}" for k, v in self.fields.items() if k in shown]
        sensitive = self.SENSITIVE_FIELDS & self.fields.keys()
        values.extend(
            f"{k}=<{(self.RECORDED if self.fields[k] else 'empty')}>"
            for k in sorted(sensitive)
        )
        withheld = sorted(self.fields.keys() - shown - sensitive)
        return (
            f"- {self.oid} {self.kind}: {', '.join(values)}; "
            f"other fields: {', '.join(withheld) or 'none'}; "
            f"links (reference:object): {', '.join(self.links) or 'none'}"
        )
