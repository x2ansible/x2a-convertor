"""Credential management types for AAP credential configuration.

This module contains data types for extracting third-party credentials
from migration plans and generating AAP-style credential configuration files
(controller_credential_types.yml, controller_credentials.yml, validate_credentials.yml).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from typing import Any

import yaml
from pydantic import BaseModel, Field, model_validator

from src.types.credential_catalog import CredentialCatalog, CredentialTypeDefinition
from src.types.credential_resources import CredentialResources


class CredentialLookup(BaseModel):
    """AAP lookup authentication and the selector for a target field."""

    credential_type: str = Field(description="Existing AAP external credential type")
    name: str = Field(
        default="",
        description="Shared source credential name, only when established by migration guidance",
    )
    existing_credential: str = Field(
        default="", description="Explicit existing AAP lookup credential reference"
    )
    inputs: dict[str, str | bool] = Field(
        default_factory=dict,
        description=(
            "Connection and authentication inputs. Secret inputs must be established "
            "Jinja variable references; omit unknown values for generated operator "
            "placeholders. A bare variable name is a literal, not a reference. "
            "Values are strings or booleans, never catalog field definitions or objects."
        ),
    )
    metadata: dict[str, str | bool] = Field(default_factory=dict)
    authentication: list[str] = Field(
        default_factory=list,
        description="Established authentication field group from the catalog",
    )

    def instance_name(self, target_name: str) -> str:
        return self.existing_credential or self.name or target_name

    def validate_fields(self, definition: CredentialTypeDefinition) -> None:
        """Check lookup contracts before rendering or accepting structured output."""
        definition.validate_metadata(self.metadata)
        definition.validate_inputs(self.inputs)
        if self.existing_credential:
            if self.inputs or self.name:
                raise ValueError(
                    "Existing lookup credentials are references, not resources to overwrite"
                )
            return
        definition.authentication_fields(self.inputs, self.authentication)

    def to_aap_credential(
        self,
        target_name: str,
        module_name: str,
        organization: str,
        definition: CredentialTypeDefinition,
    ) -> dict[str, Any] | None:
        """Validate the lookup and render new authentication inputs when needed."""
        self.validate_fields(definition)
        if self.existing_credential:
            return None
        name = self.instance_name(target_name)
        prefix = re.sub(r"\W+", "_", module_name.lower()).strip("_")
        inputs = dict(self.inputs)
        required = definition.required + definition.authentication_fields(
            inputs, self.authentication
        )
        for key in required:
            if key not in inputs or inputs[key] == "":
                variable = prefix + "_" + key
                if definition.fields[key].secret:
                    variable = "vault_" + variable
                inputs[key] = "{{ " + variable + " }}"
        definition.validate_inputs(inputs)
        return {
            "name": name,
            "credential_type": definition.name,
            "organization": organization,
            "inputs": inputs,
        }

    @staticmethod
    def secret_variable_names(
        inputs: dict[str, str | bool],
        definition: CredentialTypeDefinition,
    ) -> tuple[str, ...]:
        """Return variable references used by secret lookup fields."""
        names: list[str] = []
        for key, value in inputs.items():
            if not definition.fields[key].secret:
                continue
            name = CredentialLookup._variable_reference(value)
            if name is not None and name not in names:
                names.append(name)
        return tuple(names)

    @staticmethod
    def _variable_reference(value: str | bool) -> str | None:
        if not isinstance(value, str):
            return None
        match = re.fullmatch(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}", value)
        return match.group(1) if match else None


class CredentialField(BaseModel):
    """A single input field for an AAP credential type."""

    id: str = Field(
        description="Snake_case identifier for this field (e.g., 'api_token')"
    )
    type: str = Field(
        default="string",
        description="Field type: string or boolean",
    )
    label: str = Field(description="Human-readable label (e.g., 'API Token')")
    secret: bool = Field(
        default=False,
        description="Whether this field contains a secret value (passwords, keys, tokens)",
    )
    help_text: str = Field(
        default="",
        description="Help text describing this field",
    )

    target_field: str = Field(
        default="", description="Existing type's input field ID; defaults to id"
    )
    lookup: CredentialLookup | None = Field(
        default=None, description="External source for this field, if any"
    )

    @property
    def field_id(self) -> str:
        return self.target_field or self.id


class ExtractedCredential(BaseModel):
    """A credential extracted from a migration plan's Credentials section."""

    name: str = Field(
        description="Human-readable credential name (e.g., 'CyberArk Conjur API')"
    )
    description: str = Field(
        default="",
        description="Description of what this credential is used for",
    )
    source_provider: str = Field(
        description=(
            "Actual authentication service or secret store; direct cloud/API "
            "authentication does not imply use of that provider's secret manager"
        ),
    )
    fields: list[CredentialField] = Field(
        default_factory=list,
        description=(
            "Fields used together by one authentication identity, grouped even when "
            "the migration plan lists them separately; exclude unrelated identities"
        ),
    )
    required_fields: list[str] = Field(
        default_factory=list,
        description="Required source field IDs from fields[].id, never target_field IDs",
    )
    usage_context: str = Field(
        default="",
        description="How this credential is used in the source code (e.g., 'database connection', 'API authentication')",
    )

    credential_type: str = Field(
        default="",
        description=(
            "After grouping the identity's fields, select the non-external catalog type "
            "whose purpose and runtime bindings fit the consumer. Leave empty only "
            "when none fits; external types belong in fields[].lookup"
        ),
    )
    identity: str = Field(
        default="",
        description="Explicit shared credential name; empty means module-scoped",
    )

    @property
    def type_name(self) -> str:
        """Name a reusable type by its schema; schema changes create a new type."""
        if self.credential_type:
            return self.credential_type
        contract = sorted(
            (f.field_id, f.type, f.secret, f.id in self.required_fields or f.secret)
            for f in self.fields
        )
        digest = hashlib.sha256(json.dumps(contract).encode()).hexdigest()[:10]
        field_ids = sorted(f.field_id for f in self.fields)
        prefix = "_".join(field_ids[:2]) or "fields"
        if len(field_ids) > 2:
            prefix += f"+{len(field_ids) - 2}"
        return f"X2A {prefix} {digest}"

    def format_type_description(self) -> str:
        """Describe custom inputs and warn when a rerun changes the type contract."""
        fields = []
        for field in sorted(self.fields, key=lambda item: item.field_id):
            flags = []
            if field.secret:
                flags.append("secret")
            if field.id in self.required_fields or field.secret:
                flags.append("required")
            suffix = f" ({', '.join(flags)})" if flags else ""
            fields.append(f"{field.field_id}{suffix}")
        input_summary = ", ".join(fields) or "none"
        return (
            f"Inputs: {input_summary}. "
            "Changing the input contract on a later run can create a new AAP "
            "credential type"
        )

    def instance_name(self, module_name: str) -> str:
        return self.identity or f"{self.name} - {module_name}"

    @classmethod
    def combine(cls, credentials: list[ExtractedCredential]) -> ExtractedCredential:
        """Group only custom credentials whose types or injected variables conflict."""
        # For example, primary_password -> password and backup_password -> password
        # become separate primary_password and backup_password inputs in one custom
        # credential. Clearing target_field makes each source ID its new input and
        # injected variable name; field values and external lookups stay distinct.
        # Retain each original lookup name before the target names are combined.
        return cls(
            name=" + ".join(c.name for c in credentials),
            source_provider="multiple",
            description="Separate authentication inputs packed into one custom credential:\n"
            + "\n".join(
                f"{c.name} ({', '.join(f.id for f in c.fields)}): "
                + "; ".join(filter(None, (c.usage_context, c.description)))
                for c in credentials
            ),
            usage_context="; ".join(
                f"{c.name}: {c.usage_context}" for c in credentials
            ),
            fields=[
                f.model_copy(
                    update={
                        "target_field": "",
                        "lookup": f.lookup.model_copy(update={"name": c.name})
                        if f.lookup
                        and not f.lookup.name
                        and not f.lookup.existing_credential
                        else f.lookup,
                    }
                )
                for c in credentials
                for f in c.fields
            ],
            required_fields=[
                f.id
                for c in credentials
                for f in c.fields
                if f.id in c.required_fields or f.secret
            ],
        )

    def validate_fields(self, definition: CredentialTypeDefinition | None) -> None:
        ids = [f.id for f in self.fields]
        target_ids = [f.field_id for f in self.fields]
        if any(
            not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) for key in ids + target_ids
        ):
            raise ValueError("Invalid credential field identifier")
        if (
            not ids
            or len(ids) != len(set(ids))
            or len(target_ids) != len(set(target_ids))
        ):
            raise ValueError(
                "Distinct credential fields need distinct variable and input IDs"
            )
        if not set(self.required_fields) <= set(ids):
            raise ValueError(
                f"{self.name}: required_fields must use source field IDs from {ids}, "
                f"not target_field IDs; received {self.required_fields}"
            )
        if definition is None:
            return
        if definition.kind == "external":
            raise ValueError(
                f"{self.name}: the target credential type must be non-external. "
                "Put the external type and its authentication in the retrieved "
                "secret field's lookup; select a compatible target type or leave it empty."
            )
        fields = {f.field_id: f for f in self.fields}
        unknown = sorted(set(fields) - set(definition.fields))
        missing = sorted(set(definition.required) - set(fields))
        if unknown or missing:
            raise ValueError(
                f"{definition.name}: unknown inputs {unknown}; missing required inputs "
                f"{missing}. Map source IDs to catalog input IDs using target_field."
            )
        for key, field in fields.items():
            if field.type != definition.fields[key].type:
                raise ValueError(f"{definition.name}.{key}: incompatible field type")
            if definition.fields[key].secret and not field.secret:
                raise ValueError(
                    f"{definition.name}.{key}: field must be marked secret"
                )

    def conflicts_with(self, other: ExtractedCredential, module_name: str) -> bool:
        if self.instance_name(module_name) == other.instance_name(module_name):
            return False
        return self.type_name == other.type_name or bool(
            {f.field_id for f in self.fields} & {f.field_id for f in other.fields}
        )

    @classmethod
    def group_for_job(
        cls, credentials: list[ExtractedCredential], module_name: str
    ) -> list[ExtractedCredential]:
        """Combine connected custom conflicts; leave existing types unchanged."""
        resolved = [c for c in credentials if c.credential_type or c.identity]
        pending = [c for c in credentials if not c.credential_type and not c.identity]
        while pending:
            group = [pending.pop(0)]
            # Newly appended members also participate, so indirect conflicts are included.
            for member in group:
                matches = [c for c in pending if member.conflicts_with(c, module_name)]
                group.extend(matches)
                pending = [c for c in pending if c not in matches]
            resolved.append(group[0] if len(group) == 1 else cls.combine(group))
        return resolved

    def to_aap_type(self) -> dict[str, Any]:
        """Build a single credential type entry for controller_credential_types.yml."""
        fields = [
            _build_field_entry(
                f.model_copy(
                    update={
                        "id": f.field_id,
                        "label": f.field_id.replace("_", " ").title(),
                        "help_text": "",
                    }
                )
            )
            for f in sorted(self.fields, key=lambda f: f.field_id)
        ]

        return {
            "name": self.type_name,
            "description": self.format_type_description(),
            "kind": "cloud",
            "inputs": {
                "fields": fields,
                "required": sorted(
                    f.field_id
                    for f in self.fields
                    if f.id in self.required_fields or f.secret
                ),
            },
            "injectors": {
                "extra_vars": {
                    f.field_id: f"UNSAFE_PLACEHOLDER {{{{{f.field_id}}}}}"
                    for f in self.fields
                }
            },
        }

    def to_aap_credential(self, module_name: str, organization: str) -> dict[str, Any]:
        """Build a single credential entry for controller_credentials.yml."""
        inputs = {}
        prefix = re.sub(r"\W+", "_", (self.identity or module_name).lower()).strip("_")
        for field in self.fields:
            if field.lookup:
                continue
            variable = field.field_id if self.identity else field.id
            if not variable.startswith(prefix + "_"):
                variable = prefix + "_" + variable
            if field.secret:
                inputs[field.field_id] = "{{ " + f"vault_{variable}" + " }}"
            else:
                inputs[field.field_id] = "{{ " + variable + " }}"

        return {
            "name": self.instance_name(module_name),
            "description": self.description or f"Credential for {module_name}",
            "organization": organization,
            "credential_type": self.type_name,
            "update_secrets": True,
            "inputs": inputs,
        }


class CredentialExtractionOutput(BaseModel):
    """LLM structured output for extracting credentials from migration plan."""

    credentials: list[ExtractedCredential] = Field(
        default_factory=list,
        description="List of credentials found in the migration plan's Credentials section",
    )

    @model_validator(mode="after")
    def validate_catalog_fields(self) -> CredentialExtractionOutput:
        """Reject invalid mappings while structured-output retries can correct them."""
        catalog = CredentialCatalog.load()
        for credential in self.credentials:
            definition = (
                catalog.get(credential.credential_type)
                if credential.credential_type
                else None
            )
            credential.validate_fields(definition)
            for field in credential.fields:
                if field.lookup:
                    field.lookup.validate_fields(
                        catalog.get(field.lookup.credential_type)
                    )
        return self


@dataclass(frozen=True)
class CredentialConfig:
    """Domain state carrying rendered AAP credential YAML and variable names.

    Generated deterministically from extracted credentials -- no LLM involved
    in the YAML rendering step.
    """

    credential_types_yaml: str
    credentials_yaml: str
    validate_tasks_yaml: str
    variable_names: tuple[str, ...]
    credentials: tuple[ExtractedCredential, ...]
    input_sources_yaml: str = ""
    resources: CredentialResources = dataclass_field(
        default_factory=CredentialResources
    )

    @classmethod
    def empty(cls) -> CredentialConfig:
        """Create an empty config indicating no credentials were found."""
        return cls(
            credential_types_yaml="",
            credentials_yaml="",
            validate_tasks_yaml="",
            variable_names=(),
            credentials=(),
        )

    @property
    def has_credentials(self) -> bool:
        """Check if any credentials were extracted."""
        return len(self.credentials) > 0

    @property
    def job_credential_names(self) -> tuple[str, ...]:
        """Names of generated credentials intended for Job Template attachment."""
        return self.resources.job_credential_names

    @property
    def secret_variable_names(self) -> tuple[str, ...]:
        """Names for secret credential fields and lookup authentication inputs.

        Tasks that reference these -- directly or via a rendered template --
        must set no_log so the values never reach job output.
        """
        field_names = [
            field.id
            for cred in self.credentials
            for field in cred.fields
            if field.secret
        ]
        return tuple(
            dict.fromkeys([*field_names, *self.resources.lookup_secret_variables])
        )

    def variables_as_xml(self) -> str:
        """Render runtime bindings and secret lookup inputs for prompt embedding.

        Each variable carries its Jinja reference form and a `secret` flag so
        the write agent knows which values require no_log.
        """
        secret = set(self.secret_variable_names)
        references = self.resources.bindings
        rows = [
            f'  <variable name="{name}" '
            f'secret="{"true" if name in secret else "false"}">'
            f"{{{{ {references.get(name, name)} }}}}</variable>"
            for name in self.variable_names
        ]
        rows.extend(
            f'  <native credential_type="{name}">Automatic connection/provider authentication</native>'
            for name in self.resources.native_types
        )
        return (
            "<credential_variables>\n" + "\n".join(rows) + "\n</credential_variables>"
        )

    @classmethod
    def from_extracted(
        cls,
        credentials: list[ExtractedCredential],
        module_name: str,
        organization: str = "Default",
    ) -> CredentialConfig:
        """Build a CredentialConfig from extracted credentials.

        Renders the three YAML files deterministically using the AAP format.

        Args:
            credentials: List of extracted credentials from LLM
            module_name: Name of the module being migrated

        Returns:
            CredentialConfig with rendered YAML strings
        """
        if not credentials:
            return cls.empty()

        resources = CredentialResources.from_extracted(
            ExtractedCredential.group_for_job(credentials, module_name),
            module_name,
            organization,
        )
        return cls.from_resources(resources, tuple(credentials))

    @classmethod
    def from_resources(
        cls, resources: CredentialResources, credentials=()
    ) -> CredentialConfig:
        """Render validated resource declarations without changing the state interface."""
        return cls(
            credential_types_yaml=_render_credential_types(resources.types),
            credentials_yaml=_render_credentials(
                resources.credentials, resources.job_conflicts()
            ),
            validate_tasks_yaml=_render_validate_tasks(
                list(resources.bindings.values())
            ),
            variable_names=tuple(
                dict.fromkeys([*resources.bindings, *resources.lookup_secret_variables])
            ),
            credentials=credentials,
            input_sources_yaml=resources.render_input_sources(),
            resources=resources,
        )


# ---------------------------------------------------------------------------
# YAML Rendering (pure functions)
# ---------------------------------------------------------------------------


def _render_credential_types(credential_types: list[dict]) -> str:
    """Render controller_credential_types.yml content."""
    content = yaml.safe_dump(
        {"controller_credential_types": credential_types},
        default_flow_style=False,
        sort_keys=False,
    )
    return "---\n" + _inject_unsafe_tags(content)


def _build_field_entry(field: CredentialField) -> dict:
    """Build a single field entry for the inputs.fields list."""
    entry: dict = {
        "id": field.id,
        "type": field.type,
        "label": field.label,
    }

    if field.secret:
        entry["secret"] = True

    if field.help_text:
        entry["help_text"] = field.help_text

    return entry


def _inject_unsafe_tags(content: str) -> str:
    """Replace UNSAFE_PLACEHOLDER markers with !unsafe YAML tags.

    yaml.safe_dump cannot emit custom tags on specific values, so we use a
    placeholder string and post-process. yaml.safe_dump outputs the values
    unquoted, so we match without surrounding quotes.
    """
    return re.sub(
        r"UNSAFE_PLACEHOLDER \{\{(\w+)\}\}",
        r"!unsafe '{{ \1 }}'",
        content,
    )


def _render_credentials(
    credentials: list[dict], job_conflicts: tuple[str, ...] = ()
) -> str:
    """Render controller_credentials.yml content."""
    content = yaml.safe_dump(
        {"controller_credentials": credentials},
        default_flow_style=False,
        sort_keys=False,
    )
    comments = "".join(
        f"# WARNING: {line}\n"
        for conflict in job_conflicts
        for line in conflict.splitlines()
    )
    return "---\n" + comments + content


def _render_validate_tasks(variable_names: list[str]) -> str:
    """Render tasks/validate_credentials.yml content."""
    tasks = [
        {
            "name": "Validate required credential variables are populated",
            "ansible.builtin.assert": {
                "that": [
                    f"({var}) is defined and ({var}) is not none and ({var}) != ''"
                    for var in variable_names
                ],
                "fail_msg": "One or more required credential variables are missing or empty. "
                "Ensure the AAP credential type is attached to the job template.",
                "quiet": True,
            },
        }
    ]

    content = yaml.safe_dump(
        tasks,
        default_flow_style=False,
        sort_keys=False,
    )

    return "---\n" + content
