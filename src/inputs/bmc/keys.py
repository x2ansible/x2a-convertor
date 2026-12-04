"""Identifiers that join BladeLogic records. A missing part never establishes a join."""

from dataclasses import dataclass
from typing import ClassVar, Self

from src.inputs.bmc.consts import KeyPrefix, SourceKeyFamily


@dataclass(frozen=True)
class VersionKey:
    """A versioned identity such as `jobId` + `jobVersionId`, read under a field prefix."""

    id: str
    version: str

    MISSING: ClassVar[frozenset[str]] = frozenset({"", "null"})

    @classmethod
    def present(cls, value: str | None) -> bool:
        return value is not None and value not in cls.MISSING

    @classmethod
    def read(cls, fields: dict[str, str], prefix: str) -> Self | None:
        """Read `{prefix}Id` and `{prefix}VersionId`; None unless both are present."""
        id_ = fields.get(KeyPrefix(prefix).id_field)
        version = fields.get(KeyPrefix(prefix).version_field)
        if (
            id_ is None
            or version is None
            or not (cls.present(id_) and cls.present(version))
        ):
            return None
        return cls(id_, version)


@dataclass(frozen=True)
class SourceKey:
    """The export's `source_key`, e.g. `DBKey:SJobKeyImpl:11-2`, naming the entry definition."""

    family: str
    ids: tuple[str, ...]

    JOB_FAMILIES: ClassVar[frozenset[str]] = frozenset(
        {SourceKeyFamily.JOB, SourceKeyFamily.JOB_MODEL}
    )
    DEPOT_FAMILIES: ClassVar[frozenset[str]] = frozenset(
        {SourceKeyFamily.DEPOT_OBJECT, SourceKeyFamily.DEPOT_OBJECT_MODEL}
    )

    @classmethod
    def parse(cls, text: str) -> Self | None:
        parts = text.split(":")
        if len(parts) != 3 or parts[0] != SourceKeyFamily.PREFIX:
            return None
        return cls(parts[1], tuple(parts[2].split("-")))

    def version_key(self) -> VersionKey | None:
        if len(self.ids) < 2:
            return None
        return VersionKey(self.ids[0], self.ids[1])
