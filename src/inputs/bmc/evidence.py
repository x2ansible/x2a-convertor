"""What discovery tools established during one blueprint run.

Tools record here as they run, so the handoff does not depend on tool messages
that conversation summarization may have removed.
"""

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class BlueprintEvidence:
    script_requests: dict[Path, str] = field(default_factory=dict)
    mapping_lookups: list[str] = field(default_factory=list)

    def request_script(self, path: Path, reason: str) -> None:
        self.script_requests[path] = reason

    def record_mapping(self, result: str) -> None:
        if result not in self.mapping_lookups:
            self.mapping_lookups.append(result)

    def requested_scripts(self, resolved: list[Path]) -> dict[Path, str]:
        """Candidates in path order, excluding scripts already resolved from the entry."""
        return {
            path: self.script_requests[path]
            for path in sorted(self.script_requests)
            if path not in resolved
        }

    def mapping_evidence(self, fallback: str) -> str:
        return "\n\n".join(self.mapping_lookups) or fallback
