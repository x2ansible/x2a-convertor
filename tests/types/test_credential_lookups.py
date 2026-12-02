"""Type reuse and external references extend the existing credential model."""

import pytest
from pydantic import ValidationError

from src.types.credential import (
    CredentialConfig,
    CredentialExtractionOutput,
    CredentialField,
    CredentialLookup,
    ExtractedCredential,
)


class TestCredentialLookups:
    @staticmethod
    def credential(name="Database", variable="db_password", **kwargs):
        return ExtractedCredential(
            name=name,
            source_provider="test",
            fields=[
                CredentialField(
                    id=variable, target_field="password", label="Password", secret=True
                )
            ],
            **kwargs,
        )

    @staticmethod
    def lookup(**kwargs):
        return CredentialLookup(
            credential_type="CyberArk Conjur Secrets Manager Lookup",
            metadata={"secret_path": "arbitrary/secret"},
            **kwargs,
        )

    def test_reusable_custom_type_does_not_contain_application_name(self):
        first = CredentialConfig.from_extracted([self.credential("First")], "one")
        second = CredentialConfig.from_extracted(
            [self.credential("Other", "other_password")], "two"
        )
        assert first.resources.types == second.resources.types
        assert first.resources.credentials != second.resources.credentials
        assert first.resources.bindings == {"db_password": "password"}

    @pytest.mark.parametrize("variable", ["db_password", "orders_db_password"])
    def test_direct_input_names_do_not_include_credential_name(self, variable):
        credential = self.credential(
            "A long descriptive database credential name", variable
        )
        config = CredentialConfig.from_extracted([credential], "orders")
        assert config.resources.credentials[0]["inputs"]["password"] == (
            "{{ vault_orders_db_password }}"
        )

    def test_reusable_type_is_independent_of_field_order(self):
        credential = self.credential()
        credential.fields.append(CredentialField(id="username", label="User"))
        first = CredentialConfig.from_extracted([credential], "one")
        reordered = credential.model_copy(
            update={"fields": list(reversed(credential.fields))}
        )
        second = CredentialConfig.from_extracted([reordered], "two")
        assert first.resources.types == second.resources.types

    def test_lookup_keeps_metadata_and_does_not_emit_static_target_password(self):
        credential = self.credential()
        credential.fields[0].lookup = self.lookup(existing_credential="shared-store")
        config = CredentialConfig.from_extracted([credential], "module")
        source = config.resources.input_sources[0]
        assert source["metadata"] == {"secret_path": "arbitrary/secret"}
        assert source["source_credential"] == "shared-store"
        assert source["input_field_name"] == "password"
        assert "password" not in config.resources.credentials[0]["inputs"]

    def test_new_lookup_uses_existing_type_and_scoped_operator_inputs(self):
        credential = self.credential("A descriptive credential name")
        credential.fields[0].lookup = self.lookup(inputs={"account": "engineering"})
        config = CredentialConfig.from_extracted([credential], "module", "Engineering")
        source = next(
            c
            for c in config.resources.credentials
            if c["credential_type"] == "CyberArk Conjur Secrets Manager Lookup"
        )
        assert source["inputs"]["account"] == "engineering"
        assert source["name"] == credential.name
        assert source["inputs"]["url"] == "{{ module_url }}"
        assert source["inputs"]["api_key"] == "{{ vault_module_api_key }}"
        assert config.resources.lookup_secret_variables == ["vault_module_api_key"]
        assert (
            '<variable name="vault_module_api_key" secret="true">'
            "{{ vault_module_api_key }}</variable>"
        ) in config.variables_as_xml()
        assert config.resources.input_sources[0]["source_credential"] == source["name"]
        assert source["name"] not in config.resources.job_credentials
        assert source["organization"] == "Engineering"

    def test_explicit_lookup_secret_variable_is_registered(self):
        credential = self.credential("A descriptive credential name")
        credential.fields[0].lookup = self.lookup(
            inputs={
                "account": "engineering",
                "api_key": "{{ custom_api_key }}",
            }
        )
        config = CredentialConfig.from_extracted([credential], "module")

        assert config.resources.lookup_secret_variables == ["custom_api_key"]
        assert "custom_api_key" in config.secret_variable_names
        assert (
            '<variable name="custom_api_key" secret="true">'
            "{{ custom_api_key }}</variable>"
        ) in config.variables_as_xml()

    def test_different_lookup_providers_on_one_target_keep_distinct_sources(self):
        credential = self.credential()
        credential.fields[0].lookup = self.lookup(name="Primary lookup")
        credential.fields.append(
            CredentialField(
                id="service_token",
                label="Token",
                secret=True,
                lookup=CredentialLookup(
                    credential_type="HashiCorp Vault Secret Lookup",
                    name="Secondary lookup",
                    inputs={"url": "https://vault.example", "api_version": "v2"},
                    metadata={
                        "secret_path": "applications/service",
                        "secret_key": "token",
                    },
                ),
            )
        )
        config = CredentialConfig.from_extracted([credential], "module")
        sources = {row["source_credential"] for row in config.resources.input_sources}
        assert sources == {"Primary lookup", "Secondary lookup"}
        assert sources <= {row["name"] for row in config.resources.credentials}
        assert credential.instance_name("module") not in sources

    def test_known_aws_type_is_reused_with_correct_injection(self):
        credential = ExtractedCredential(
            name="Cloud",
            source_provider="direct",
            credential_type="Amazon Web Services",
            fields=[
                CredentialField(
                    id="access_key", target_field="username", label="Access key"
                ),
                CredentialField(
                    id="secret_key",
                    target_field="password",
                    label="Secret key",
                    secret=True,
                ),
            ],
        )
        output = CredentialExtractionOutput(credentials=[credential])
        config = CredentialConfig.from_extracted(output.credentials, "role")
        assert not config.resources.types
        assert set(config.resources.credentials[0]["inputs"]) == {
            "username",
            "password",
        }
        assert set(config.resources.bindings) == {"access_key", "secret_key"}
        assert "AWS_ACCESS_KEY_ID" in config.resources.bindings["access_key"]
        assert "AWS_SECRET_ACCESS_KEY" in config.resources.bindings["secret_key"]
        assert 'secret="true"' in config.variables_as_xml()

    def test_unrelated_custom_types_are_not_grouped(self):
        other = ExtractedCredential(
            name="SSH material",
            source_provider="direct",
            fields=[CredentialField(id="private_key", label="Key", secret=True)],
        )
        config = CredentialConfig.from_extracted([self.credential(), other], "role")
        assert len(config.resources.job_credentials) == 2

    def test_only_conflicting_custom_types_are_grouped(self):
        first = self.credential(
            "Primary", "primary_password", usage_context="Orders database"
        )
        second = self.credential(
            "Secondary", "secondary_password", usage_context="Billing database"
        )
        config = CredentialConfig.from_extracted(
            [first, second],
            "role",
        )
        assert len(config.resources.job_credentials) == 1
        assert set(config.resources.bindings) == {
            "primary_password",
            "secondary_password",
        }
        description = config.resources.credentials[0]["description"]
        assert "Primary (primary_password): Orders database" in description
        assert "Secondary (secondary_password): Billing database" in description

    @pytest.mark.parametrize("grouped", [False, True])
    def test_unnamed_lookup_authentication_does_not_share_operator_variables(
        self, grouped
    ):
        credentials = [
            self.credential("Primary", "primary_password"),
            self.credential("Secondary", "secondary_password"),
        ]
        for credential in credentials:
            credential.fields[0].lookup = self.lookup()
            if not grouped:
                credential.fields[0].target_field = credential.fields[0].id
        config = CredentialConfig.from_extracted(credentials, "service")
        lookups = [
            row
            for row in config.resources.credentials
            if row["credential_type"] == "CyberArk Conjur Secrets Manager Lookup"
        ]
        assert {row["name"] for row in lookups} == {"Primary", "Secondary"}
        assert len({row["inputs"]["api_key"] for row in lookups}) == 2
        assert all(
            row["inputs"]["api_key"].startswith("{{ vault_service_") for row in lookups
        )
        assert len(config.resources.input_sources) == 2

    def test_explicitly_shared_lookup_still_uses_one_authentication_resource(self):
        credentials = [
            self.credential("Primary", "primary_password"),
            self.credential("Secondary", "secondary_password"),
        ]
        for credential in credentials:
            credential.fields[0].lookup = self.lookup(
                name="Shared lookup", inputs={"api_key": "{{ established_api_key }}"}
            )
        config = CredentialConfig.from_extracted(credentials, "service")
        lookups = [
            row
            for row in config.resources.credentials
            if row["name"] == "Shared lookup"
        ]
        assert len(lookups) == 1
        assert lookups[0]["inputs"]["api_key"] == "{{ established_api_key }}"
        assert {row["source_credential"] for row in config.resources.input_sources} == {
            "Shared lookup"
        }

    def test_explicit_custom_identity_is_preserved_during_grouping(self):
        shared = self.credential(
            "Shared", "shared_password", identity="Existing application identity"
        )
        config = CredentialConfig.from_extracted(
            [shared, self.credential("Local", "local_password")], "service"
        )
        assert "Existing application identity" in config.resources.job_credentials
        assert len(config.resources.job_credentials) == 2

    def test_aws_secret_lookup_uses_catalog_authentication_and_selectors(self):
        credential = self.credential()
        name = "AWS Secrets Manager lookup"
        metadata = {"region_name": "eu-west-1", "secret_name": "app/password"}
        credential.fields[0].lookup = CredentialLookup(
            credential_type=name, metadata=metadata
        )
        output = CredentialExtractionOutput(credentials=[credential])
        config = CredentialConfig.from_extracted(output.credentials, "service")
        lookup = next(
            row
            for row in config.resources.credentials
            if row["credential_type"] == name
        )
        assert lookup["inputs"] == {
            "aws_access_key": "{{ service_aws_access_key }}",
            "aws_secret_key": "{{ vault_service_aws_secret_key }}",
        }
        assert config.resources.input_sources[0]["metadata"] == metadata

    def test_indirect_custom_conflicts_are_grouped_together(self):
        first = self.credential("First", "first_password")
        second = self.credential("Second", "second_token")
        second.fields[0].target_field = "token"
        bridge = self.credential("Bridge", "bridge_password")
        bridge.fields.append(
            CredentialField(
                id="bridge_token", target_field="token", label="Token", secret=True
            )
        )
        config = CredentialConfig.from_extracted([first, second, bridge], "role")
        assert len(config.resources.job_credentials) == 1
        assert set(config.resources.bindings) == {
            "first_password",
            "second_token",
            "bridge_password",
            "bridge_token",
        }

    def test_distinct_credentials_with_same_variable_are_rejected_not_merged(self):
        with pytest.raises(ValueError, match="distinct variable"):
            CredentialConfig.from_extracted(
                [self.credential("First"), self.credential("Second")], "role"
            )

    def test_invalid_lookup_type_or_selector_is_rejected(self):
        for lookup in (
            CredentialLookup(credential_type="Machine"),
            CredentialLookup(credential_type="CyberArk Conjur Secrets Manager Lookup"),
            CredentialLookup(credential_type="Invented Vault"),
        ):
            credential = self.credential()
            credential.fields[0].lookup = lookup
            with pytest.raises(ValueError):
                CredentialConfig.from_extracted([credential], "role")

    def test_missing_lookup_api_version_becomes_an_operator_placeholder(self):
        credential = self.credential()
        credential.fields[0].lookup = CredentialLookup(
            credential_type="HashiCorp Vault Secret Lookup",
            inputs={"url": "https://vault.example"},
            metadata={"secret_path": "service", "secret_key": "password"},
        )
        config = CredentialConfig.from_extracted([credential], "application")
        source = next(
            c
            for c in config.resources.credentials
            if c["credential_type"] == "HashiCorp Vault Secret Lookup"
        )
        assert source["inputs"]["api_version"] == "{{ application_api_version }}"

    def test_invalid_literal_lookup_api_version_is_rejected(self):
        credential = self.credential()
        credential.fields[0].lookup = CredentialLookup(
            credential_type="HashiCorp Vault Secret Lookup",
            inputs={"url": "https://vault.example", "api_version": "v3"},
            metadata={"secret_path": "service", "secret_key": "password"},
        )
        with pytest.raises(ValueError, match="api_version: unsupported choice"):
            CredentialConfig.from_extracted([credential], "application")

    def test_approle_authentication_is_not_changed_to_token(self):
        credential = self.credential()
        credential.fields[0].lookup = CredentialLookup(
            credential_type="HashiCorp Vault Secret Lookup",
            authentication=["role_id", "secret_id"],
            inputs={"url": "https://vault.example", "api_version": "v2"},
            metadata={
                "secret_backend": "applications",
                "secret_path": "service",
                "secret_key": "password",
            },
        )
        config = CredentialConfig.from_extracted([credential], "role")
        source = next(
            c
            for c in config.resources.credentials
            if c["credential_type"] == "HashiCorp Vault Secret Lookup"
        )
        assert "role_id" in source["inputs"] and "secret_id" in source["inputs"]
        assert "token" not in source["inputs"]


class TestCredentialExtractionValidation:
    @pytest.mark.parametrize(
        ("lookup_type", "auth_field", "metadata"),
        [
            (
                "HashiCorp Vault Secret Lookup",
                "token",
                {"secret_path": "service", "secret_key": "password"},
            ),
            (
                "CyberArk Conjur Secrets Manager Lookup",
                "api_key",
                {"secret_path": "service/password"},
            ),
        ],
    )
    @pytest.mark.parametrize("value", ["LOOKUP_TOKEN", "{{ lookup_token }}", None])
    def test_lookup_authentication_is_validated_before_rendering(
        self, lookup_type, auth_field, metadata, value
    ):
        credential = TestCredentialLookups.credential()
        credential.fields[0].lookup = CredentialLookup(
            credential_type=lookup_type,
            inputs={auth_field: value} if value is not None else {},
            metadata=metadata,
        )
        if value == "LOOKUP_TOKEN":
            with pytest.raises(ValidationError, match="supply an operator variable"):
                CredentialExtractionOutput(credentials=[credential])
            return
        output = CredentialExtractionOutput(credentials=[credential])
        config = CredentialConfig.from_extracted(output.credentials, "service")
        source = next(
            row
            for row in config.resources.credentials
            if row["credential_type"] == lookup_type
        )
        assert source["inputs"][auth_field] == (
            value or "{{ vault_service_" + auth_field + " }}"
        )

    @pytest.mark.parametrize(
        ("credential_type", "expected"),
        [
            ("Amazon Web Services", "missing required inputs"),
            ("HashiCorp Vault Secret Lookup", "non-external"),
            ("Unknown provider", "Unsupported credential type"),
        ],
    )
    def test_invalid_catalog_mapping_is_a_structured_output_error(
        self, credential_type, expected
    ):
        credential = ExtractedCredential(
            name="Service",
            source_provider="direct",
            credential_type=credential_type,
            fields=[CredentialField(id="access_key_id", label="Access key")],
        )
        with pytest.raises(ValidationError, match=expected):
            CredentialExtractionOutput(credentials=[credential])

    def test_unknown_catalog_input_is_a_structured_output_error(self):
        credential = ExtractedCredential(
            name="Cloud",
            source_provider="direct",
            credential_type="Amazon Web Services",
            fields=[
                CredentialField(id="access_key", target_field="username", label="Key"),
                CredentialField(
                    id="secret_key",
                    target_field="password",
                    label="Secret",
                    secret=True,
                ),
                CredentialField(
                    id="region",
                    target_field="not_a_catalog_input",
                    label="Region",
                ),
            ],
        )
        with pytest.raises(ValidationError, match="unknown inputs"):
            CredentialExtractionOutput(credentials=[credential])

    def test_catalog_secret_input_must_be_marked_secret(self):
        credential = ExtractedCredential(
            name="Cloud",
            source_provider="direct",
            credential_type="Amazon Web Services",
            fields=[
                CredentialField(id="access_key", target_field="username", label="Key"),
                CredentialField(
                    id="secret_key", target_field="password", label="Secret"
                ),
            ],
        )
        with pytest.raises(ValidationError, match="must be marked secret"):
            CredentialExtractionOutput(credentials=[credential])

    def test_required_fields_feedback_identifies_source_ids(self):
        credential = ExtractedCredential(
            name="Cloud",
            source_provider="direct",
            credential_type="Amazon Web Services",
            required_fields=["username", "password"],
            fields=[
                CredentialField(id="access_key", target_field="username", label="Key"),
                CredentialField(
                    id="secret_key",
                    target_field="password",
                    label="Secret",
                    secret=True,
                ),
            ],
        )
        with pytest.raises(ValidationError) as error:
            CredentialExtractionOutput(credentials=[credential])
        feedback = str(error.value)
        assert "required_fields" in feedback and "source field IDs" in feedback
        assert "access_key" in feedback and "secret_key" in feedback
        assert "target_field" in feedback


class TestCredentialResourceConflicts:
    def test_conflicting_resource_declarations_raise_value_error(self):
        credentials = [
            ExtractedCredential(
                name="Primary",
                source_provider="direct",
                identity="shared",
                fields=[CredentialField(id="username", label="Username")],
            ),
            ExtractedCredential(
                name="Secondary",
                source_provider="direct",
                identity="shared",
                fields=[CredentialField(id="token", label="Token", secret=True)],
            ),
        ]
        with pytest.raises(
            ValueError, match="Conflicting credential resource declarations"
        ):
            CredentialConfig.from_extracted(credentials, "service")
