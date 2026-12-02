"""Checked-in AAP field contracts shared by extraction and validation."""

from __future__ import annotations

from functools import cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, Field


class CatalogField(BaseModel):
    description: str = ""
    type: Literal["string", "boolean"] = "string"
    secret: bool = False
    choices: list[str] = Field(default_factory=list)
    binding: str = ""

    def expression(self) -> str:
        mode, _, name = self.binding.partition(":")
        if mode == "env":
            return "lookup('ansible.builtin.env', '" + name + "')"
        if mode == "file":
            return (
                "lookup('ansible.builtin.file', lookup('ansible.builtin.env', '"
                + name
                + "'))"
            )
        if mode == "var":
            return name
        raise ValueError("No supported runtime binding in credential catalog")

    def validate_value(self, value: str | bool, context: str) -> None:
        reference = (
            isinstance(value, str) and value.startswith("{{ ") and value.endswith(" }}")
        )
        if self.type == "boolean" and not isinstance(value, bool) and not reference:
            raise ValueError(f"{context}: expected a boolean")
        if self.type == "string" and not isinstance(value, str):
            raise ValueError(f"{context}: expected a string")
        if self.choices and not reference and value not in self.choices:
            raise ValueError(f"{context}: unsupported choice")
        if self.secret and not reference:
            raise ValueError(
                f"{context}: supply an operator variable, never a secret value; "
                "omit unknown inputs to generate operator placeholders"
            )


class CredentialTypeDefinition(BaseModel):
    name: str
    kind: str
    purpose: str
    fields: dict[str, CatalogField]
    required: list[str] = Field(default_factory=list)
    metadata: dict[str, CatalogField] = Field(default_factory=dict)
    required_metadata: list[str] = Field(default_factory=list)
    authentication: list[list[str]] = Field(default_factory=list)

    def validate_inputs(self, values: dict[str, str | bool]) -> None:
        for key, value in values.items():
            if key not in self.fields:
                raise ValueError(f"{self.name}: unknown input field {key}")
            self.fields[key].validate_value(value, f"{self.name}.{key}")

    def authentication_fields(
        self, inputs: dict[str, str | bool], selected: list[str]
    ) -> list[str]:
        if selected and selected not in self.authentication:
            raise ValueError(f"{self.name}: unsupported authentication field group")
        if not self.authentication:
            return []
        matching = [
            group
            for group in self.authentication
            if any(inputs.get(key) for key in group)
        ]
        if len(matching) > 1 or (selected and matching and matching[0] != selected):
            raise ValueError(f"{self.name}: ambiguous authentication methods")
        return selected or (matching[0] if matching else self.authentication[0])

    def validate_metadata(self, values: dict[str, str | bool]) -> None:
        if self.kind != "external":
            raise ValueError(f"{self.name}: input source must use an external type")
        for key, value in values.items():
            if key not in self.metadata:
                raise ValueError(f"{self.name}: unknown lookup metadata {key}")
            self.metadata[key].validate_value(value, f"{self.name}.{key}")
            if isinstance(value, str) and "{{" in value:
                raise ValueError(
                    f"{self.name}.{key}: lookup selectors must be resolved, not dynamic"
                )
        missing = [
            key
            for key in self.required_metadata
            if key not in values or values[key] in ("", None)
        ]
        if missing:
            raise ValueError(
                f"{self.name}: missing lookup metadata: {', '.join(missing)}"
            )


class CredentialCatalog(BaseModel):
    types: list[CredentialTypeDefinition]

    @classmethod
    @cache
    def load(cls) -> CredentialCatalog:
        path = Path(__file__).with_name("credential_catalog.yml")
        return cls.model_validate(yaml.safe_load(path.read_text()))

    def get(self, name: str) -> CredentialTypeDefinition:
        result = next((item for item in self.types if item.name == name), None)
        if result is None:
            raise ValueError(f"Unsupported credential type: {name}")
        return result

    def format_for_prompt(self) -> str:
        return yaml.safe_dump(self.model_dump(exclude_defaults=True), sort_keys=False)
