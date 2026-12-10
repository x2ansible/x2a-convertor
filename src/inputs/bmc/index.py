"""Lookups over an export's records, built once instead of scanning per join."""

from collections import defaultdict
from dataclasses import dataclass
from typing import ClassVar, Self

from src.inputs.bmc.consts import ExportField, KeyPrefix, ObjectClass, SourceKeyFamily
from src.inputs.bmc.keys import SourceKey, VersionKey
from src.inputs.bmc.objects import ExportObject


@dataclass(frozen=True)
class ObjectIndex:
    """Joins only consider active (non-deleted) records; `objects` keeps them all."""

    objects: tuple[ExportObject, ...]
    by_oid: dict[str, ExportObject]
    by_kind: dict[str, list[ExportObject]]
    incoming: dict[str, list[tuple[ExportObject, str]]]
    jobs_by_key: dict[VersionKey, list[ExportObject]]
    jobs_by_id: dict[str, list[ExportObject]]
    by_owner: dict[tuple[str, str, VersionKey], list[ExportObject]]
    by_field: dict[tuple[str, str, str], list[ExportObject]]
    position: dict[int, int]

    OWNER_PREFIXES: ClassVar[tuple[str, ...]] = (
        KeyPrefix.JOB,
        KeyPrefix.BATCH_JOB,
        KeyPrefix.DEPOT_OBJECT,
        KeyPrefix.TEMPLATE,
        KeyPrefix.CR_GROUP,
        KeyPrefix.COMPLIANCE_RULE,
    )
    FIELD_KEYS: ClassVar[tuple[str, ...]] = (ExportField.FILE_LOCATION_ID,)

    @classmethod
    def from_objects(cls, objects: list[ExportObject]) -> Self:
        by_kind: dict[str, list[ExportObject]] = defaultdict(list)
        incoming: dict[str, list[tuple[ExportObject, str]]] = defaultdict(list)
        jobs: dict[VersionKey, list[ExportObject]] = defaultdict(list)
        jobs_by_id: dict[str, list[ExportObject]] = defaultdict(list)
        owners: dict[tuple[str, str, VersionKey], list[ExportObject]] = defaultdict(
            list
        )
        values: dict[tuple[str, str, str], list[ExportObject]] = defaultdict(list)
        for obj in objects:
            by_kind[obj.kind].append(obj)
            for ref, target in obj.link_targets():
                incoming[target].append((obj, ref))
            if not obj.active:
                continue
            for prefix in cls.OWNER_PREFIXES:
                if key := obj.key(prefix):
                    owners[obj.kind, prefix, key].append(obj)
            for name in cls.FIELD_KEYS:
                if value := obj.value(name):
                    values[obj.kind, name, value].append(obj)
            if obj.is_job and (key := obj.key(KeyPrefix.JOB)):
                jobs[key].append(obj)
                jobs_by_id[key.id].append(obj)
        return cls(
            tuple(objects),
            {obj.oid: obj for obj in reversed(objects)},
            dict(by_kind),
            dict(incoming),
            dict(jobs),
            dict(jobs_by_id),
            dict(owners),
            dict(values),
            {id(obj): i for i, obj in enumerate(objects)},
        )

    @staticmethod
    def unique(candidates: list[ExportObject]) -> ExportObject | None:
        """The single candidate; ambiguity is never resolved by XML order."""
        return candidates[0] if len(candidates) == 1 else None

    def get(self, oid: str) -> ExportObject | None:
        return self.by_oid.get(oid)

    def of_kind(self, *kinds: str) -> list[ExportObject]:
        """Active records of the given classes, in export order."""
        found = [o for kind in kinds for o in self.by_kind.get(kind, []) if o.active]
        return self._in_export_order(found)

    def jobs(self, key: VersionKey | None) -> list[ExportObject]:
        return self.jobs_by_key.get(key, []) if key else []

    def other_versions(self, key: VersionKey) -> list[ExportObject]:
        """Active jobs that share `key.id` at a different version, in export order."""
        return [
            job
            for job in self.jobs_by_id.get(key.id, [])
            if job.key(KeyPrefix.JOB) != key
        ]

    def depots(self, key: VersionKey | None) -> list[ExportObject]:
        return self.owned(key, KeyPrefix.DEPOT_OBJECT, ObjectClass.DEPOT_OBJECT)

    def templates(self, key: VersionKey | None) -> list[ExportObject]:
        return self.owned(key, KeyPrefix.TEMPLATE, ObjectClass.TEMPLATE)

    def owned(
        self, key: VersionKey | None, prefix: str, *kinds: str
    ) -> list[ExportObject]:
        """Active records of `kinds` whose `{prefix}Id`/`{prefix}VersionId` equal `key`."""
        if key is None:
            return []
        found = [
            o for kind in kinds for o in self.by_owner.get((kind, prefix, key), [])
        ]
        return self._in_export_order(found)

    def with_field(self, kind: str, name: str, value: str | None) -> list[ExportObject]:
        return self.by_field.get((kind, name, value), []) if value else []

    def source_candidates(self, key: SourceKey) -> list[ExportObject]:
        if key.family == SourceKeyFamily.EXTENDED_CLASS:
            return [
                obj
                for obj in self.of_kind(ObjectClass.EXTENDED_OBJECT_CLASS)
                if key.ids == (obj.fields.get(ExportField.EXTENDED_OBJECT_CLASS_ID),)
            ]
        version = key.version_key()
        if key.family in SourceKey.JOB_FAMILIES:
            return self.jobs(version)
        if key.family in SourceKey.DEPOT_FAMILIES:
            return self.depots(version)
        return []

    def _in_export_order(self, objects: list[ExportObject]) -> list[ExportObject]:
        return sorted(objects, key=lambda obj: self.position[id(obj)])
