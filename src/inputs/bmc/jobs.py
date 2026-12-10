"""The job tree: which jobs a batch runs, nested, in exported sequence order.

Built only from non-deleted, versioned `SBatchJobJob` memberships. A member exported
only at another version is joined by `jobId` and labelled (see `Membership`). A job that
is a member of several batches appears under each of them; a membership that leads back
to one of its own ancestors is shown once and marked as a cycle instead of followed.
"""

from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self

from src.inputs.bmc.consts import ExportField, KeyPrefix
from src.inputs.bmc.objects import ExportObject

if TYPE_CHECKING:
    from src.inputs.bmc.graph import ExecutionGraph, Membership


@dataclass(frozen=True)
class JobNode:
    """One job reached through `membership` (None for a root), with its own members."""

    job: ExportObject | None
    membership: "Membership | None"
    children: tuple["JobNode", ...] = ()
    cycle: bool = False

    @property
    def oid(self) -> str | None:
        return self.job.oid if self.job else None

    def step(self) -> str:
        """`step N via O..` for a member; empty for a root."""
        if self.membership is None:
            return ""
        seq = self.membership.link.fields.get(ExportField.SEQUENCE_ID) or "?"
        return f"step {seq} via {self.membership.link.oid}"

    def membership_facts(self) -> list[str]:
        """The step and, when the recorded version is not exported, how it was joined."""
        note = self.membership.version_note() if self.membership else ""
        return [fact for fact in (self.step(), note) if fact]

    def label(self) -> str:
        if self.job:
            return self.job.label()
        fields = self.membership.link.fields if self.membership else {}
        job_id = fields.get(ExportField.JOB_ID, "?")
        version = fields.get(ExportField.JOB_VERSION_ID, "?")
        return f"unresolved job {job_id} v{version}"

    def walk(
        self, ancestors: tuple["JobNode", ...] = ()
    ) -> Iterator[tuple[tuple["JobNode", ...], "JobNode"]]:
        """Depth-first (ancestors, node) pairs, in sequence order."""
        yield ancestors, self
        for child in self.children:
            yield from child.walk((*ancestors, self))


@dataclass(frozen=True)
class JobFacts:
    """What each job is configured with: depot object (and its type), template and job options.

    Option values are never included; this text reaches model prompts.
    """

    by_job: dict[str, list[str]]

    @classmethod
    def from_graph(cls, graph: "ExecutionGraph") -> Self:
        facts: dict[str, list[str]] = defaultdict(list)
        for b in graph.depot_bindings:
            facts[b.job.oid].append(
                f"depot object {cls._version(b.depot, KeyPrefix.DEPOT_OBJECT)} "
                f"({b.depot.oid}, {b.depot.object_type_label()}) via {b.link.oid}"
            )
        for t in graph.template_bindings:
            name = t.template.fields.get(ExportField.NAME, "")
            facts[t.job.oid].append(
                f"template {name} {cls._version(t.template, KeyPrefix.TEMPLATE)} "
                f"({t.template.oid}) via {t.link.oid}"
            )
        for job in graph.index.objects:
            if job.is_job and job.active and (options := graph.job_options(job)):
                facts[job.oid].append(cls._options(options))
        return cls(dict(facts))

    @staticmethod
    def _version(obj: ExportObject, prefix: KeyPrefix) -> str:
        return f"{obj.fields.get(prefix.id_field, '?')} v{obj.fields.get(prefix.version_field, '?')}"

    @staticmethod
    def _options(records: list[ExportObject]) -> str:
        refs = ", ".join(
            f"{r.fields.get(ExportField.OPTION_ID) or '?'} ({r.oid})" for r in records
        )
        return f"job options {refs}"

    def of(self, oid: str | None) -> list[str]:
        return self.by_job.get(oid or "", [])


@dataclass(frozen=True)
class JobTree:
    """Job trees rooted at the entry (`roots`) and at batches it does not reach (`detached`)."""

    roots: tuple[JobNode, ...]
    detached: tuple[JobNode, ...]
    facts: JobFacts

    @classmethod
    def from_graph(cls, graph: "ExecutionGraph") -> Self:
        members = cls._members_by_parent(graph.memberships)
        build = _TreeBuilder(members)
        entry = graph.entry()
        roots = (build.node(entry, None, ()),) if entry else ()
        reached = {node.oid for root in roots for _, node in root.walk()}
        detached = tuple(
            build.node(top, None, ())
            for top in cls._top_level(graph.memberships)
            if top.oid not in reached
        )
        return cls(roots, detached, JobFacts.from_graph(graph))

    @staticmethod
    def _members_by_parent(
        memberships: list["Membership"],
    ) -> dict[str, list["Membership"]]:
        members: dict[str, list[Membership]] = defaultdict(list)
        for member in memberships:
            if member.parent:
                members[member.parent.oid].append(member)
        for group in members.values():
            group.sort(key=lambda m: (m.sequence() < 0, m.sequence(), m.link.oid))
        return dict(members)

    @staticmethod
    def _top_level(memberships: list["Membership"]) -> list[ExportObject]:
        """Batches that have members but are not a member of any batch, in export order."""
        children = {m.child.oid for m in memberships if m.child}
        tops: dict[str, ExportObject] = {}
        for member in memberships:
            if member.parent and member.parent.oid not in children:
                tops.setdefault(member.parent.oid, member.parent)
        return list(tops.values())

    @property
    def has_members(self) -> bool:
        return any(node.children for node in (*self.roots, *self.detached))

    def nodes(self) -> Iterator[tuple[tuple[JobNode, ...], JobNode]]:
        for root in (*self.roots, *self.detached):
            yield from root.walk()

    def order(self, oid: str | None) -> int:
        """First depth-first position of a job; jobs outside every tree sort last."""
        nodes = list(self.nodes())
        found = (i for i, (_, n) in enumerate(nodes) if oid and n.oid == oid)
        return next(found, len(nodes))

    def positions(self, oid: str | None) -> list[str]:
        """Every path from a root to the job, e.g. `Daily (O1) → RedHat (O2, step 1 via O9)`."""
        detached = {root.oid for root in self.detached}
        return [
            self._path(ancestors, node, (ancestors or (node,))[0].oid in detached)
            for ancestors, node in self.nodes()
            if oid is not None and node.oid == oid
        ]

    @staticmethod
    def _path(ancestors: tuple[JobNode, ...], node: JobNode, detached: bool) -> str:
        def hop(n: JobNode) -> str:
            name = n.job.fields.get(ExportField.NAME, "") if n.job else n.label()
            ref = ", ".join([*filter(None, [n.oid]), *n.membership_facts()])
            return f"`{name}` ({ref})"

        path = " → ".join(hop(n) for n in (*ancestors, node))
        if detached:
            return f"{path} (batch tree not reached from the entry)"
        return path if ancestors else f"{path} (the entry)"

    def format_lines(self) -> list[str]:
        """Indented Markdown list: the entry tree first, then detached batch trees."""
        lines = [line for root in self.roots for line in self._node_lines(root, 0)]
        if self.detached:
            lines.append("Batch trees in the export that the entry does not reach:")
            lines.extend(
                line for root in self.detached for line in self._node_lines(root, 0)
            )
        return lines

    def format_section(self) -> str:
        """Plan section body: the tree, or why there is none."""
        if not self.roots and not self.detached:
            return "Entry job unresolved; no job tree evidenced."
        note = (
            "Each member job is listed under the batch that runs it, in exported "
            "`sequenceId` order (a step, not an instance), with its `SBatchJobJob` "
            "membership record and what that job is configured with. Script inputs and "
            "options in Parameters and Options belong to the job named in their "
            "heading, not to the entry."
        )
        if not self.has_members:
            note = "The entry is not a batch job; no batch membership is evidenced."
        return "\n\n".join([note, "\n".join(self.format_lines())])

    def _node_lines(self, node: JobNode, depth: int) -> list[str]:
        facts = [*node.membership_facts(), *self.facts.of(node.oid)]
        if node.cycle:
            facts.append("cycle: already an ancestor, not expanded")
        suffix = f" — {'; '.join(facts)}" if facts else ""
        line = f"{'  ' * depth}- {node.label()}{suffix}"
        return [
            line,
            *(sub for c in node.children for sub in self._node_lines(c, depth + 1)),
        ]


@dataclass(frozen=True)
class _TreeBuilder:
    members: dict[str, list["Membership"]]

    def node(
        self,
        job: ExportObject | None,
        membership: "Membership | None",
        ancestors: tuple[str, ...],
    ) -> JobNode:
        if job is None:
            return JobNode(None, membership)
        if job.oid in ancestors:
            return JobNode(job, membership, cycle=True)
        path = (*ancestors, job.oid)
        children = tuple(
            self.node(m.child, m, path) for m in self.members.get(job.oid, [])
        )
        return JobNode(job, membership, children)
