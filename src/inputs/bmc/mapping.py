"""Read import placement, not execution or filesystem locations, from mapping.xml."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Self
from xml.etree.ElementTree import Element, ParseError

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import parse

from src.inputs.bmc.consts import ExportFile, MappingElement


@dataclass(frozen=True)
class MappingRow:
    locator: str
    source_type: str
    name: str
    destination: str
    group_id: str = ""

    @classmethod
    def from_element(cls, item: Element, kind: str, index: int) -> Self:
        locator = f"{ExportFile.MAPPING} {kind}[{index}]"
        if kind == MappingElement.GRAMMAR:
            return cls(
                locator,
                MappingElement.GRAMMAR_TYPE,
                item.findtext("{*}source_grammar", ""),
                item.findtext("{*}target_grammar", ""),
            )
        return cls(
            locator,
            item.findtext("{*}source_object/{*}object_type", ""),
            item.findtext("{*}source_object/{*}object_name", ""),
            item.findtext("{*}containing_group", ""),
            item.findtext("{*}source_object/{*}group_id", ""),
        )

    def describe(self) -> str:
        if self.source_type == MappingElement.GRAMMAR_TYPE:
            return f"{self.locator}: source grammar {self.name or '?'} → import grammar {self.destination or '?'}"
        return (
            f"{self.locator}: {self.source_type or '?'} {self.name or '?'} "
            f"(source group_id={self.group_id or '?'}) → import group {self.destination or '?'}"
        )


@dataclass
class ImportMapping:
    status: str = "Mapping not applicable."
    rows: list[MappingRow] = field(default_factory=list)
    parsed: bool = False

    @classmethod
    def from_manifest(cls, manifest: Path) -> Self:
        path = manifest.with_name(ExportFile.MAPPING)
        try:
            if path.is_symlink() or not path.is_file():
                return cls("No readable regular companion mapping.xml.")
            if path.stat().st_size > 4 * 1024**2:
                return cls("Companion mapping.xml exceeds inspection limit.")
            root = parse(path).getroot()
        except (OSError, ParseError, DefusedXmlException):
            return cls("Companion mapping.xml unreadable.")
        if root is None or root.tag.split("}")[-1] != "mapping":
            return cls("Companion mapping.xml has an unrecognized root.")
        rows = [
            MappingRow.from_element(item, kind, index)
            for kind in (MappingElement.GROUPED_OBJECT, MappingElement.GRAMMAR)
            for index, item in enumerate(root.findall(f"{{*}}{kind}"), 1)
        ]
        return cls(
            f"mapping.xml: {len(rows)} import mapping rows; "
            f"{len(root) - len(rows)} unsupported entries.",
            rows,
            parsed=True,
        )

    def lookup(self, query: str = "", offset: int = 0) -> str:
        """Search literal text, never interpret paths in the mapping as files to open."""
        if not self.rows:
            return self.status
        needle = query.casefold()
        matches = [
            line for row in self.rows if needle in (line := row.describe()).casefold()
        ]
        return self._page(matches, offset)

    def placements(
        self, name: str, source_type: str, group_id: str, offset: int
    ) -> str:
        matches = [
            row.describe()
            for row in self.rows
            if name
            and row.name == name
            and row.source_type != MappingElement.GRAMMAR_TYPE
            and (not source_type or row.source_type == source_type)
            and (not group_id or row.group_id == group_id)
        ]
        return self._page(matches, offset)

    def _page(self, matches: list[str], offset: int) -> str:
        page = matches[offset : offset + 20]
        more = (
            [f"More matches: use offset={offset + 20}."]
            if offset + 20 < len(matches)
            else []
        )
        return "\n".join(
            [self.status, *(page or ["No matching rows on this page."]), *more]
        )
