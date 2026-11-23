"""Credential extraction remains best effort during migration."""

from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml
from langchain_core.exceptions import LangChainException

from src.exporters.credential_agent import CredentialAgent
from src.exporters.state import ExportState
from src.exporters.to_ansible import MigrationPhase, ToAnsibleSubagent
from src.exporters.types import MigrationCategory
from src.types import AnsibleModule, Checklist, DocumentFile
from src.types.credential import (
    CredentialConfig,
    CredentialExtractionOutput,
    CredentialField,
    CredentialLookup,
    ExtractedCredential,
)
from src.types.telemetry import AgentMetrics


class TestCredentialAgent:
    @staticmethod
    def state():
        return ExportState(
            user_message="Migrate",
            path="source",
            module=AnsibleModule("service"),
            module_migration_plan=DocumentFile(
                path=Path("module.md"), content="Module plan"
            ),
            high_level_migration_plan=DocumentFile(
                path=Path("project.md"), content="Project plan"
            ),
            directory_listing=[],
            current_phase=MigrationPhase.PLANNING,
            write_attempt_counter=0,
            validation_attempt_counter=0,
            validation_report="",
            last_output="",
            checklist=Checklist("service", MigrationCategory),
        )

    @staticmethod
    def agent(result):
        agent = object.__new__(CredentialAgent)
        agent._log = MagicMock()
        agent.invoke_structured = MagicMock(return_value=result)
        return agent

    @staticmethod
    def builtin_accounts(credential_type, fields):
        return [
            ExtractedCredential(
                name=account,
                source_provider="direct",
                credential_type=credential_type,
                fields=[
                    CredentialField(
                        id=f"{account}_{field}",
                        target_field=field,
                        label=field,
                        secret=field == "password",
                    )
                    for field in fields
                ],
            )
            for account in ("primary", "archive")
        ]

    def test_failed_extraction_continues_without_credentials(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)
        result = self.agent(None).execute(self.state(), None)
        assert not result.failed
        assert result.credential_config == CredentialConfig.empty()
        assert not result.role_path.exists()

    @pytest.mark.parametrize(
        "error",
        [LangChainException("Parsing failed"), RuntimeError("Model unavailable")],
    )
    def test_extraction_exceptions_do_not_fail_migration(
        self, error, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)
        agent = self.agent(None)
        agent.invoke_structured = MagicMock(side_effect=error)
        result = agent.execute(self.state(), None)
        assert not result.failed
        assert result.credential_config == CredentialConfig.empty()
        assert not result.role_path.exists()

    def test_successful_empty_extraction_and_metrics(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        agent = self.agent(CredentialExtractionOutput())
        metrics = MagicMock()
        invoke_structured = MagicMock(return_value=CredentialExtractionOutput())
        agent.invoke_structured = invoke_structured
        result = agent.execute(self.state(), metrics)
        assert not result.failed
        assert result.credential_config == CredentialConfig.empty()
        assert invoke_structured.call_args.args[2] is metrics
        assert not result.role_path.exists()

    @pytest.mark.parametrize(
        ("credential_type", "fields"),
        [
            ("Amazon Web Services", ["username", "password"]),
            ("VMware vCenter", ["host", "username", "password"]),
        ],
    )
    def test_conflicting_accounts_are_preserved_with_yaml_warning(
        self, credential_type, fields, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)
        credentials = self.builtin_accounts(credential_type, fields)
        lookup = CredentialLookup(
            credential_type="HashiCorp Vault Secret Lookup",
            inputs={"url": "https://vault.example", "api_version": "v2"},
            metadata={"secret_path": "service", "secret_key": "password"},
        )
        credentials.append(
            ExtractedCredential(
                name="Application",
                source_provider="hashicorp_vault",
                fields=[
                    CredentialField(
                        id="app_password", label="Password", secret=True, lookup=lookup
                    )
                ],
            )
        )
        agent = self.agent(None)
        invoke_structured = MagicMock(
            return_value=CredentialExtractionOutput(credentials=credentials)
        )
        agent.invoke_structured = invoke_structured
        result = agent.execute(self.state(), None)
        config = result.credential_config
        assert config is not None
        assert not result.failed and config.has_credentials
        invoke_structured.assert_called_once()
        assert len(config.resources.credentials) == 4
        assert set(config.resources.job_credentials) == {
            "primary - service",
            "archive - service",
            "Application - service",
        }
        assert config.resources.input_sources[0]["metadata"] == lookup.metadata
        output = (
            result.role_path / "aap-configuration/controller_credentials.yml"
        ).read_text()
        feedback = "\n".join(
            line for line in output.splitlines() if line.startswith("# WARNING:")
        )
        assert (
            yaml.safe_load(output)["controller_credentials"]
            == config.resources.credentials
        )
        assert credential_type in feedback
        assert "primary" in feedback and "archive" in feedback
        assert "cannot all be attached" in feedback
        assert "separate jobs" in feedback
        tasks = yaml.safe_load(config.validate_tasks_yaml)
        assert "ansible.builtin.assert" in tasks[0]
        assert not any("ansible.builtin.fail" in task for task in tasks)

    def test_workflow_continues_to_planning_after_failed_extraction(self):
        orchestrator = object.__new__(ToAnsibleSubagent)
        state = self.state()
        orchestrator.module = state.module
        orchestrator._scaffold_project = MagicMock(side_effect=lambda state: state)
        orchestrator._initialize = MagicMock(side_effect=lambda state: state)
        orchestrator.discovery_agent = MagicMock(side_effect=lambda state: state)
        extractor = self.agent(None)
        orchestrator.credential_agent = MagicMock(
            side_effect=lambda state: extractor.execute(state, None)
        )
        planning_agent = MagicMock(
            side_effect=lambda state: state.mark_failed("Stop after reaching planning")
        )
        orchestrator.planning_agent = planning_agent
        for name in (
            "write_agent",
            "molecule_agent",
            "review_agent",
            "validation_agent",
        ):
            setattr(orchestrator, name, lambda current: current)
        result = orchestrator._create_workflow().invoke(state)
        assert result["failed"]
        assert result["failure_reason"] == "Stop after reaching planning"
        planning_agent.assert_called_once()


class TestCredentialSelection:
    @pytest.mark.eval
    def test_vault_api_path_is_translated_to_logical_selector(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)
        plan = """## Credentials
The application's database_password is retrieved from HashiCorp Vault KV v2.
The source performs GET https://vault.example/v1/records/data/teams/data/service
with ENV['VAULT_TOKEN'] as its authentication token, then reads the password key
from response.data.data. The logical secret path includes a segment named data.
The token is used only to retrieve this application password.
"""
        state = TestCredentialAgent.state().update(
            module_migration_plan=DocumentFile(path=Path("module.md"), content=plan)
        )
        agent = CredentialAgent()
        credentials = agent._extract_credentials(
            agent._build_extraction_prompt(state), AgentMetrics(name="Vault selector")
        )
        assert len(credentials) == 1
        assert credentials[0].credential_type == ""
        config = CredentialConfig.from_extracted(credentials, "service")
        assert len(config.resources.input_sources) == 1
        source = config.resources.input_sources[0]
        metadata = source["metadata"]
        backend = metadata.get("secret_backend")
        logical_path = metadata["secret_path"].lstrip("/")
        if not backend:
            backend, _, logical_path = logical_path.partition("/")
        assert backend == "records"
        assert logical_path == "teams/data/service"
        assert metadata["secret_key"] == "password"
        lookup = next(
            row
            for row in config.resources.credentials
            if row["name"] == source["source_credential"]
        )
        assert lookup["credential_type"] == "HashiCorp Vault Secret Lookup"
        assert lookup["inputs"]["api_version"] == "v2"

    @pytest.mark.eval
    @pytest.mark.parametrize(
        ("plan", "expected_type", "input_fields", "bindings", "lookup_type"),
        [
            pytest.param(
                """## Credentials
### Access key
ENV['AWS_ACCESS_KEY_ID'] authenticates an S3 SDK client.
### Secret key
ENV['AWS_SECRET_ACCESS_KEY'] is paired with that access key for the same client.
""",
                "Amazon Web Services",
                {"username", "password"},
                {"AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"},
                "",
                id="split-cloud-authentication",
            ),
            pytest.param(
                """## Credentials
### Endpoint
virtualization_endpoint is the vCenter URL for a VMware provisioning client.
### Login
operator_login is that client's vCenter username.
### Password
operator_secret is the password for the same vCenter account.
All three are operator-supplied inputs for one provisioning identity.
""",
                "VMware vCenter",
                {"host", "username", "password"},
                {"VMWARE_HOST", "VMWARE_USER", "VMWARE_PASSWORD"},
                "",
                id="unrelated-field-names-same-identity",
            ),
            pytest.param(
                """## Credentials
### Application database password
database_password authenticates the application's PostgreSQL connection.
Retrieve it with CyberArk Conjur from secret_path=services/inventory/db/password.
The Conjur URL is https://conjur.example and the account is engineering.
### Lookup authentication
The Conjur username and API key are operator-supplied inputs used only to
retrieve that database password. No AAP source credential already exists.
""",
                "",
                set(),
                set(),
                "CyberArk Conjur Secrets Manager Lookup",
                id="lookup-application-secret-needs-custom-target",
            ),
        ],
    )
    def test_selects_types_by_consumer(
        self,
        plan,
        expected_type,
        input_fields,
        bindings,
        lookup_type,
        tmp_path,
        monkeypatch,
    ):
        monkeypatch.chdir(tmp_path)
        state = TestCredentialAgent.state().update(
            module_migration_plan=DocumentFile(path=Path("module.md"), content=plan)
        )
        agent = CredentialAgent()
        metrics = AgentMetrics(name="Credential selection")
        credentials = agent._extract_credentials(
            agent._build_extraction_prompt(state), metrics
        )
        assert len(credentials) == 1, (
            "Group one authentication identity into one target"
        )
        target = credentials[0]
        assert target.credential_type == expected_type
        config = CredentialConfig.from_extracted(credentials, "service")
        assert len(config.resources.types) == (0 if expected_type else 1)
        if input_fields:
            assert {field.field_id for field in target.fields} == input_fields
            assert set(config.resources.credentials[0]["inputs"]) == input_fields
        for binding in bindings:
            assert any(binding in value for value in config.resources.bindings.values())
        assert len(config.resources.input_sources) == (1 if lookup_type else 0)
        if lookup_type:
            assert target.fields[0].lookup is not None
            assert target.fields[0].lookup.credential_type == lookup_type
            source = config.resources.input_sources[0]
            assert source["metadata"] == {
                "secret_path": "services/inventory/db/password"
            }
            assert (
                source["input_field_name"]
                not in config.resources.credentials[0]["inputs"]
            )
            assert len(config.resources.credentials) == 2
