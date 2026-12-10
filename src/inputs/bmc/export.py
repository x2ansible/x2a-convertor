"""Load structural evidence from one extracted BladeLogic export, without executing payloads.

Loading is the only job of this module. Joins live in `ObjectIndex` / `ExecutionGraph`,
parameters in `ScriptParameters` and text views in `ExportInventory`; each is built once,
on first use, from the immutable load result.
"""

from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import ClassVar, Self
from xml.etree.ElementTree import Element, ParseError

from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import iterparse, parse

from src.inputs.bmc.consts import ExportFile
from src.inputs.bmc.graph import ExecutionGraph
from src.inputs.bmc.index import ObjectIndex
from src.inputs.bmc.inventory import ExportInventory
from src.inputs.bmc.mapping import ImportMapping
from src.inputs.bmc.objects import ExportObject
from src.inputs.bmc.parameters import ScriptParameters

__all__ = ["BladeLogicExport", "ExportObject"]


@dataclass(frozen=True)
class BladeLogicExport:
    path: Path
    source_key: str
    objects: list[ExportObject]
    artifacts: list[Path]
    relationships: dict[str, str] = field(default_factory=dict)
    packages: list[str] = field(default_factory=list)
    mapping: ImportMapping = field(default_factory=ImportMapping)

    PACKAGE_DESCRIPTORS: ClassVar[frozenset[str]] = ExportFile.package_descriptors()
    # Errors that make an export unreadable rather than a bug in the reader.
    LOAD_ERRORS: ClassVar[tuple[type[Exception], ...]] = (
        OSError,
        ValueError,
        ParseError,
        DefusedXmlException,
    )

    @classmethod
    def is_package_descriptor(cls, path: Path) -> bool:
        return path.name.lower() in cls.PACKAGE_DESCRIPTORS

    @classmethod
    def from_path(cls, path: Path) -> Self:
        # TODO: support standalone bldeploy.xml packages (no blexport.xml). Only
        # package descriptors bundled inside a blexport.xml export are read today.
        xml = cls.locate(path)
        root = parse(xml).getroot()
        if root is None or root.tag.split("}")[-1] != "model_object_graph":
            raise ValueError(f"Not a BladeLogic object graph: {xml}")
        artifacts = cls.bundled_files(xml.parent)
        return cls(
            xml,
            root.findtext("{*}source_key") or "not exported",
            [
                ExportObject.from_element(e)
                for e in root.findall("{*}object_list/{*}object_info")
            ],
            artifacts,
            {
                ref.attrib["id"]: cls.relationship_schema(ref)
                for ref in root.findall("{*}relationship_list/{*}reference")
                if "id" in ref.attrib
            },
            [
                cls.package_summary(xml.parent, p)
                for p in artifacts
                if cls.is_package_descriptor(p)
            ],
            mapping=ImportMapping.from_manifest(xml),
        )

    @classmethod
    def locate(cls, path: Path) -> Path:
        if cls.is_package_descriptor(path) or any(
            (path / name).is_file() and not (path / ExportFile.MANIFEST).exists()
            for name in cls.PACKAGE_DESCRIPTORS
        ):
            raise ValueError(
                f"Standalone package descriptors are not supported yet: {path}; "
                f"select an extracted export folder with {ExportFile.MANIFEST}"
            )
        if (
            path.is_file()
            and path.name == ExportFile.MANIFEST
            and not path.is_symlink()
        ):
            return path
        direct = path / ExportFile.MANIFEST
        if direct.is_file() and not direct.is_symlink():
            return direct
        matches = [
            p
            for p in path.rglob(ExportFile.MANIFEST)
            if not p.is_symlink() and p.is_file()
        ]
        if len(matches) != 1:
            raise ValueError(
                f"Expected one {ExportFile.MANIFEST} under {path}, found {len(matches)}; select an extracted export folder"
            )
        return matches[0]

    @staticmethod
    def bundled_files(root: Path) -> list[Path]:
        files = root / ExportFile.FILES_DIR
        if files.is_symlink():
            return []
        return sorted(
            p.relative_to(root)
            for p in files.rglob("*")
            if not p.is_symlink() and p.is_file()
        )

    @staticmethod
    def relationship_schema(ref: Element) -> str:
        maps = [
            f"{pair.findtext('{*}local_field_name', '?')} → {pair.findtext('{*}target_field_name', '?')}"
            for pair in ref.findall("{*}field_map_list/{*}field_map")
        ]
        return f"{ref.get('source', '?')} → {ref.get('target', '?')} ({ref.get('type', '?')}); fields: {', '.join(maps) or 'not declared'}"

    @staticmethod
    def package_summary(root: Path, relative: Path) -> str:
        counts: Counter[str] = Counter()
        examples = []
        try:
            for _, item in iterparse(root / relative, events=("end",)):
                tag = item.tag.rsplit("}", 1)[-1]
                action = item.get("Action") or (
                    "declared" if tag == "EXTERNALCMD" else ""
                )
                if action:
                    counts[f"{tag} {action}"] += 1
                    if counts[f"{tag} {action}"] <= 2:
                        examples.append(
                            f"{tag} {action}: {item.get('Path') or item.get('ItemId', '?')}"
                        )
                item.clear()
        except (ParseError, DefusedXmlException, OSError):
            return f"{relative}: descriptor unreadable; actions unknown"
        return f"{relative}: declared action counts {dict(counts)}; examples: {'; '.join(examples)}. Command bodies not analyzed."

    @cached_property
    def index(self) -> ObjectIndex:
        return ObjectIndex.from_objects(self.objects)

    @cached_property
    def graph(self) -> ExecutionGraph:
        return ExecutionGraph(self.index, self.source_key, tuple(self.artifacts))

    @cached_property
    def parameters(self) -> ScriptParameters:
        return ScriptParameters.from_index(self.index)

    @cached_property
    def inventory(self) -> ExportInventory:
        return ExportInventory(self)

    def scripts(self) -> list[Path]:
        return [p for p in self.artifacts if p.suffix.lower() == ".nsh"]

    def referenced_scripts(self) -> list[Path]:
        return self.graph.referenced_scripts()

    def entry_object(self) -> str:
        return self.inventory.entry_object()

    def describe_object(self, oid: str) -> str:
        return self.inventory.describe_object(oid)

    def format_discovery_brief(self) -> str:
        return self.inventory.format_discovery_brief()

    def format_summary(self) -> str:
        return self.inventory.format_summary()
