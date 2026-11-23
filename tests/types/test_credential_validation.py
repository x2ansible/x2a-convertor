"""Evaluate generated credential assertions using Ansible's template engine."""

import pytest
import yaml
from ansible.plugins.loader import init_plugin_loader
from ansible.template import Templar, trust_as_template

from src.types.credential import CredentialConfig, CredentialField, ExtractedCredential
from src.types.credential_catalog import CatalogField
from src.types.credential_resources import CredentialResources


class TestCredentialRuntimeValidation:
    @pytest.fixture(autouse=True, scope="class")
    @classmethod
    def initialize_plugins(cls):
        init_plugin_loader()

    @staticmethod
    def validate(config, variables=None):
        templar = Templar(variables=variables or {})
        tasks = yaml.safe_load(config.validate_tasks_yaml)
        return all(
            templar.evaluate_conditional(trust_as_template(condition))
            for condition in tasks[0]["ansible.builtin.assert"]["that"]
        )

    @pytest.mark.parametrize(
        ("value", "expected"), [(None, False), ("", False), ("example-token", True)]
    )
    def test_environment_binding_must_be_populated(self, monkeypatch, value, expected):
        key = "X2A_TEST_CREDENTIAL"
        monkeypatch.delenv(key, raising=False)
        if value is not None:
            monkeypatch.setenv(key, value)
        resources = CredentialResources(
            bindings={"service_token": CatalogField(binding=f"env:{key}").expression()}
        )
        assert self.validate(CredentialConfig.from_resources(resources)) is expected

    @pytest.mark.parametrize(
        ("variables", "expected"),
        [
            ({}, False),
            ({"password": ""}, False),
            ({"password": None}, False),
            ({"password": "example-password"}, True),
        ],
    )
    def test_custom_secret_must_be_populated(self, variables, expected):
        credential = ExtractedCredential(
            name="Database",
            source_provider="direct",
            fields=[CredentialField(id="password", label="Password", secret=True)],
        )
        config = CredentialConfig.from_extracted([credential], "service")
        assert self.validate(config, variables) is expected

    def test_false_boolean_passes(self):
        credential = ExtractedCredential(
            name="Service",
            source_provider="direct",
            fields=[
                CredentialField(id="verify_ssl", label="Verify SSL", type="boolean")
            ],
        )
        config = CredentialConfig.from_extracted([credential], "service")
        assert self.validate(config, {"verify_ssl": False})
