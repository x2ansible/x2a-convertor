"""NSH parameter definitions, job-level script inputs and options, resolved once.

Joins require complete versioned keys; records with an incomplete key stay alone
rather than being merged with another owner or parameter.
"""

from collections.abc import Callable, Hashable
from dataclasses import dataclass
from typing import Self

from src.inputs.bmc.consts import ExportField, KeyPrefix, ObjectClass
from src.inputs.bmc.index import ObjectIndex
from src.inputs.bmc.objects import ExportObject


@dataclass(frozen=True)
class DefinitionGroup:
    """SNshParameter definitions stored on one depot object version, in nshIndex order."""

    definitions: list[ExportObject]
    depot: ExportObject | None

    @property
    def first(self) -> ExportObject:
        return self.definitions[0]


@dataclass(frozen=True)
class ParameterInput:
    """Runtime records configuring one script parameter, and the definitions they name."""

    records: list[ExportObject]
    candidates: list[ExportObject]

    @property
    def first(self) -> ExportObject:
        return self.records[0]

    @property
    def definition(self) -> ExportObject | None:
        return ObjectIndex.unique(self.candidates)


@dataclass(frozen=True)
class JobScriptInputs:
    """How one job version configures the inputs of one script depot version."""

    job: ExportObject | None
    inputs: list[ParameterInput]

    @property
    def first(self) -> ExportObject:
        return self.inputs[0].first


@dataclass(frozen=True)
class OptionGroup:
    """Option records sharing one owner key, with the owner when it is unique."""

    records: list[ExportObject]
    owner: ExportObject | None

    @property
    def first(self) -> ExportObject:
        return self.records[0]


@dataclass(frozen=True)
class ScriptParameters:
    definitions: list[DefinitionGroup]
    job_inputs: list[JobScriptInputs]
    job_options: list[OptionGroup]
    depot_options: list[OptionGroup]

    RUNTIME_KINDS = (
        ObjectClass.JOB_NSH_PARAM_RUNTIME,
        ObjectClass.JOB_NSH_PARAMETER_VALUE,
    )

    @classmethod
    def from_index(cls, index: ObjectIndex) -> Self:
        return cls(
            cls._definitions(index),
            cls._job_inputs(index),
            [
                OptionGroup(
                    group, ObjectIndex.unique(index.jobs(group[0].key(KeyPrefix.JOB)))
                )
                for group in cls.group(
                    index.of_kind(ObjectClass.JOB_OPTION_VALUE),
                    lambda r: r.key(KeyPrefix.JOB),
                )
            ],
            [
                OptionGroup(
                    group,
                    ObjectIndex.unique(
                        index.depots(group[0].key(KeyPrefix.DEPOT_OBJECT))
                    ),
                )
                for group in cls.group(
                    index.of_kind(ObjectClass.DEPOT_OBJECT_OPTION_VALUE),
                    lambda r: r.key(KeyPrefix.DEPOT_OBJECT),
                )
            ],
        )

    @staticmethod
    def group(
        records: list[ExportObject], key: Callable[[ExportObject], Hashable | None]
    ) -> list[list[ExportObject]]:
        """Group by a complete key, in first-seen order. Missing keys never share a group."""
        groups: dict[Hashable, list[ExportObject]] = {}
        for record in records:
            value = key(record)
            groups.setdefault(
                value if value is not None else ("unkeyed", record.oid), []
            ).append(record)
        return list(groups.values())

    @staticmethod
    def nsh_index_order(obj: ExportObject) -> tuple[bool, int, str]:
        index = obj.fields.get(ExportField.NSH_INDEX, "")
        numeric = index.isascii() and index.isdigit()
        return (not numeric, int(index) if numeric else 0, obj.oid)

    @classmethod
    def _definitions(cls, index: ObjectIndex) -> list[DefinitionGroup]:
        # Group by raw owner fields so definitions with the same incomplete owner render together.
        groups = cls.group(
            index.of_kind(ObjectClass.NSH_PARAMETER),
            lambda d: (
                d.fields.get(ExportField.DEPOT_OBJECT_ID),
                d.fields.get(ExportField.DEPOT_OBJECT_VERSION_ID),
            ),
        )
        return [
            DefinitionGroup(
                sorted(group, key=cls.nsh_index_order),
                ObjectIndex.unique(index.depots(group[0].key(KeyPrefix.DEPOT_OBJECT))),
            )
            for group in groups
        ]

    @classmethod
    def _job_inputs(cls, index: ObjectIndex) -> list[JobScriptInputs]:
        def owner_key(record: ExportObject) -> Hashable | None:
            job = record.key(KeyPrefix.JOB)
            depot = record.key(KeyPrefix.DEPOT_OBJECT)
            return (job, depot) if job and depot else None

        return [
            JobScriptInputs(
                ObjectIndex.unique(index.jobs(group[0].key(KeyPrefix.JOB))),
                [
                    ParameterInput(inputs, cls._candidates(index, inputs[0]))
                    for inputs in cls.group(
                        group, lambda r: r.value(ExportField.NSH_PARAMETER_ID)
                    )
                ],
            )
            for group in cls.group(index.of_kind(*cls.RUNTIME_KINDS), owner_key)
        ]

    @staticmethod
    def _candidates(index: ObjectIndex, record: ExportObject) -> list[ExportObject]:
        param = record.value(ExportField.NSH_PARAMETER_ID)
        if param is None:
            return []
        return [
            d
            for d in index.owned(
                record.key(KeyPrefix.DEPOT_OBJECT),
                KeyPrefix.DEPOT_OBJECT,
                ObjectClass.NSH_PARAMETER,
            )
            if d.value(ExportField.NSH_PARAMETER_ID) == param
        ]
