"""Resolved, versioned joins from the export's entry to the scripts it configures."""

from collections import defaultdict
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Self

from src.inputs.bmc.consts import ExportField, ExportFile, KeyPrefix, ObjectClass
from src.inputs.bmc.index import ObjectIndex
from src.inputs.bmc.jobs import JobTree
from src.inputs.bmc.keys import SourceKey
from src.inputs.bmc.objects import ExportObject
from src.inputs.bmc.templates import TemplateCatalog


@dataclass(frozen=True)
class Membership:
    """A non-deleted SBatchJobJob record and the batch and child it resolves to.

    A batch records its members by `jobId` + `jobVersionId`, but an export can hold
    only a later version of a member (the job was edited after it joined the batch).
    When no job matches the recorded version, `other_versions` lists the exported
    versions of that `jobId`, and the child is joined only if there is exactly one.
    """

    link: ExportObject
    parent: ExportObject | None
    child: ExportObject | None
    other_versions: tuple[ExportObject, ...] = ()

    @classmethod
    def from_link(cls, link: ExportObject, graph: "ExecutionGraph") -> Self:
        parent = graph.job_for(link, KeyPrefix.BATCH_JOB)
        recorded = link.key(KeyPrefix.JOB)
        if recorded is None or graph.index.jobs(recorded):
            return cls(link, parent, graph.job_for(link, KeyPrefix.JOB))
        versions = tuple(graph.index.other_versions(recorded))
        return cls(link, parent, ObjectIndex.unique(list(versions)), versions)

    def sequence(self) -> int:
        seq = self.link.fields.get(ExportField.SEQUENCE_ID, "")
        return int(seq) if seq.isascii() and seq.isdigit() else -1

    def version_note(self) -> str:
        """Why the child was joined by `jobId` alone, or why it could not be."""
        if not self.other_versions:
            return ""
        recorded = self.link.fields.get(ExportField.JOB_VERSION_ID, "?")
        if self.child:
            held = self.child.fields.get(ExportField.JOB_VERSION_ID, "?")
            return f"membership names v{recorded}, export holds only v{held}: joined by jobId"
        held = ", ".join(
            f"v{job.fields.get(ExportField.JOB_VERSION_ID, '?')} ({job.oid})"
            for job in self.other_versions
        )
        return (
            f"membership names v{recorded}, export holds {held}: ambiguous, not joined"
        )


@dataclass(frozen=True)
class DepotBinding:
    """A job bound to exactly one versioned depot object through SJobDepotObject."""

    link: ExportObject
    job: ExportObject
    depot: ExportObject


@dataclass(frozen=True)
class TemplateBinding:
    """A job bound to exactly one versioned template through SJobTemplate."""

    link: ExportObject
    job: ExportObject
    template: ExportObject


@dataclass(frozen=True)
class FileLocation:
    """Depot object -> SDepotObjectLocation -> SFileLocation -> export-relative path."""

    location: ExportObject
    file: ExportObject

    @property
    def path(self) -> Path:
        return Path(ExportFile.FILES_DIR) / self.file.fields.get(
            ExportField.RELATIVE_PATH, ""
        )


@dataclass(frozen=True)
class ExecutionGraph:
    index: ObjectIndex
    source_key: str
    artifacts: tuple[Path, ...]

    def entry(self) -> ExportObject | None:
        """Resolve the source key only when it identifies one active definition."""
        key = SourceKey.parse(self.source_key)
        if key is None:
            return None
        return ObjectIndex.unique(self.index.source_candidates(key))

    def job_for(self, link: ExportObject, prefix: str) -> ExportObject | None:
        jobs = self.index.jobs(link.key(prefix))
        if prefix == KeyPrefix.BATCH_JOB:
            jobs = [job for job in jobs if job.kind == ObjectClass.BATCH_JOB]
        return ObjectIndex.unique(jobs)

    @cached_property
    def memberships(self) -> list[Membership]:
        return [
            Membership.from_link(link, self)
            for link in self.index.of_kind(ObjectClass.BATCH_JOB_JOB)
        ]

    @cached_property
    def depot_bindings(self) -> list[DepotBinding]:
        bindings = []
        for link in self.index.of_kind(ObjectClass.JOB_DEPOT_OBJECT):
            job = self.job_for(link, KeyPrefix.JOB)
            depot = ObjectIndex.unique(
                self.index.depots(link.key(KeyPrefix.DEPOT_OBJECT))
            )
            if job and depot:
                bindings.append(DepotBinding(link, job, depot))
        return bindings

    @cached_property
    def template_bindings(self) -> list[TemplateBinding]:
        bindings = []
        for link in self.index.of_kind(ObjectClass.JOB_TEMPLATE):
            job = self.job_for(link, KeyPrefix.JOB)
            template = ObjectIndex.unique(
                self.index.templates(link.key(KeyPrefix.TEMPLATE))
            )
            if job and template:
                bindings.append(TemplateBinding(link, job, template))
        return bindings

    def job_options(self, job: ExportObject) -> list[ExportObject]:
        """Non-deleted SJobOptionValue records owned by this job version."""
        return self.index.owned(
            job.key(KeyPrefix.JOB), KeyPrefix.JOB, ObjectClass.JOB_OPTION_VALUE
        )

    @cached_property
    def job_tree(self) -> JobTree:
        return JobTree.from_graph(self)

    @cached_property
    def template_content(self) -> TemplateCatalog:
        return TemplateCatalog.from_graph(self)

    def file_locations(self, depot: ExportObject) -> list[FileLocation]:
        locations = self.index.owned(
            depot.key(KeyPrefix.DEPOT_OBJECT),
            KeyPrefix.DEPOT_OBJECT,
            ObjectClass.DEPOT_OBJECT_LOCATION,
        )
        resolved = (
            (
                loc,
                ObjectIndex.unique(
                    self.index.with_field(
                        ObjectClass.FILE_LOCATION,
                        ExportField.FILE_LOCATION_ID,
                        loc.value(ExportField.FILE_LOCATION_ID),
                    )
                ),
            )
            for loc in locations
        )
        return [FileLocation(loc, file) for loc, file in resolved if file]

    def locations(self, depot: ExportObject) -> str:
        paths = [
            f"{f.location.oid} → {f.file.oid} {f.path} "
            f"({'bundled' if f.path in self.artifacts else 'not found at exported path'})"
            for f in self.file_locations(depot)
        ]
        return "; ".join(paths) or "file location unresolved"

    def referenced_scripts(self) -> list[Path]:
        """Follow known, versioned joins; never open paths suggested by model text."""
        entry = self.entry()
        if entry is None:
            return []
        children = self._children()
        bundled = {p for p in self.artifacts if p.suffix.lower() == ".nsh"}
        pending, seen, paths = [entry], set(), set()
        while pending:
            obj = pending.pop()
            if obj.oid in seen:
                continue
            seen.add(obj.oid)
            pending.extend(children[obj.oid])
            if obj.kind == ObjectClass.DEPOT_OBJECT:
                paths.update(
                    f.path for f in self.file_locations(obj) if f.path in bundled
                )
        return sorted(paths)

    def _children(self) -> dict[str, list[ExportObject]]:
        children: dict[str, list[ExportObject]] = defaultdict(list)
        for member in self.memberships:
            if member.parent and member.child:
                children[member.parent.oid].append(member.child)
        for binding in self.depot_bindings:
            children[binding.job.oid].append(binding.depot)
        return children
