"""AAP declarations and runtime bindings assembled from extracted credentials."""

from __future__ import annotations

import hashlib
from typing import TYPE_CHECKING, Any

import yaml
from pydantic import BaseModel, Field

from src.types.credential_catalog import CatalogField, CredentialCatalog

if TYPE_CHECKING:
    from src.types.credential import (
        CredentialField,
        ExtractedCredential,
    )


class CredentialResources(BaseModel):
    types: list[dict[str, Any]] = Field(default_factory=list)
    credentials: list[dict[str, Any]] = Field(default_factory=list)
    input_sources: list[dict[str, Any]] = Field(default_factory=list)
    bindings: dict[str, str] = Field(default_factory=dict)
    native_types: list[str] = Field(default_factory=list)
    job_credentials: dict[str, str] = Field(default_factory=dict)
    lookup_secret_variables: list[str] = Field(
        default_factory=list,
        description="Secret operator variables used to configure lookup credentials",
    )

    @property
    def job_credential_names(self) -> tuple[str, ...]:
        """Return only the credentials extracted for this migration run."""
        return tuple(self.job_credentials)

    @classmethod
    def from_extracted(
        cls, credentials: list[ExtractedCredential], module_name: str, organization: str
    ) -> CredentialResources:
        catalog = CredentialCatalog.load()
        result = cls()
        for credential in credentials:
            result._add_credential(credential, module_name, organization, catalog)
        result._add_lookups(credentials, module_name, organization, catalog)
        return result

    @staticmethod
    def _add_row(
        rows: list[dict[str, Any]], row: dict[str, Any], keys: tuple[str, ...]
    ) -> None:
        previous = next((r for r in rows if all(r[k] == row[k] for k in keys)), None)
        if previous is not None and previous != row:
            raise ValueError("Conflicting credential resource declarations")
        if previous is None:
            rows.append(row)

    def _add_credential(
        self,
        credential: ExtractedCredential,
        module_name: str,
        organization: str,
        catalog: CredentialCatalog,
    ) -> None:
        definition = (
            catalog.get(credential.credential_type)
            if credential.credential_type
            else None
        )
        credential.validate_fields(definition)
        if definition is None:
            self._add_row(self.types, credential.to_aap_type(), ("name",))
        row = credential.to_aap_credential(module_name, organization)
        if definition:
            definition.validate_inputs(row["inputs"])
        self._add_row(self.credentials, row, ("organization", "name"))
        self.job_credentials[row["name"]] = credential.type_name
        for field in credential.fields:
            binding = (
                definition.fields[field.field_id].binding
                if definition
                else "var:" + field.field_id
            )
            self._bind(field, binding, credential.type_name)

    def _add_lookups(
        self,
        credentials: list[ExtractedCredential],
        module_name: str,
        organization: str,
        catalog: CredentialCatalog,
    ) -> None:
        """Assemble lookups together so independent authentication stays separate."""
        lookups = [
            (credential, field, field.lookup)
            for credential in credentials
            for field in credential.fields
            if field.lookup is not None
        ]
        names = {
            lookup.instance_name(credential.name)
            for credential, _, lookup in lookups
            if not lookup.existing_credential
        }
        for credential, field, lookup in lookups:
            name = lookup.instance_name(credential.name)
            scope = lookup.name or module_name
            if len(names) > 1:
                # Hash the name too: punctuation normalizes to underscores.
                suffix = hashlib.sha256(name.encode()).hexdigest()[:8]
                scope = f"{module_name}_{name}_{suffix}"
            definition = catalog.get(lookup.credential_type)
            row = lookup.to_aap_credential(
                credential.name,
                scope,
                organization,
                definition,
            )
            if row is not None:
                self._add_row(self.credentials, row, ("organization", "name"))
                for variable in lookup.secret_variable_names(row["inputs"], definition):
                    if variable not in self.lookup_secret_variables:
                        self.lookup_secret_variables.append(variable)
            self.input_sources.append(
                {
                    "source_credential": name,
                    "target_credential": credential.instance_name(module_name),
                    "input_field_name": field.field_id,
                    "metadata": lookup.metadata,
                }
            )

    def _bind(self, field: CredentialField, binding: str, type_name: str) -> None:
        if binding == "native":
            if type_name not in self.native_types:
                self.native_types.append(type_name)
            return
        expression = CatalogField(binding=binding).expression()
        if field.type == "boolean":
            expression += " | bool"
        if field.id in self.bindings and self.bindings[field.id] != expression:
            raise ValueError(f"Conflicting credential variable: {field.id}")
        self.bindings[field.id] = expression

    def job_conflicts(self) -> tuple[str, ...]:
        """Describe deployment conflicts without discarding valid declarations."""
        names_by_type: dict[str, list[str]] = {}
        for name, type_name in self.job_credentials.items():
            names_by_type.setdefault(type_name, []).append(name)
        return tuple(
            f"Multiple credentials of type {type_name}: {', '.join(names)}. "
            "These credentials can coexist in AAP, but cannot all be attached to "
            "the same job template. Use separate jobs or explicit "
            "task-level authentication with independently scoped inputs."
            for type_name, names in names_by_type.items()
            if len(names) > 1
        )

    def render_input_sources(self) -> str:
        return "---\n" + yaml.safe_dump(
            {"controller_credential_input_sources": self.input_sources}, sort_keys=False
        )
