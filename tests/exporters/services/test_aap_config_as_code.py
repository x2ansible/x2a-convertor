from pathlib import Path

import pytest
import yaml

from src.exporters.models import AAPConfigSpec
from src.exporters.services.aap_config_as_code import AAPConfigAsCodeGenerator
from src.exporters.state import ExportState
from src.exporters.to_ansible import MigrationPhase, ToAnsibleSubagent
from src.exporters.types import MigrationCategory
from src.types import AnsibleModule, Checklist, DocumentFile


def create_state(tmp_path: Path, spec: AAPConfigSpec) -> ExportState:
    plan = DocumentFile(path=Path("plan.md"), content="# Plan")
    return ExportState(
        user_message="migrate this",
        path=str(tmp_path),
        module=AnsibleModule("sample-role"),
        module_migration_plan=plan,
        high_level_migration_plan=plan,
        directory_listing=[],
        current_phase=MigrationPhase.MOLECULE_TESTING,
        write_attempt_counter=0,
        validation_attempt_counter=0,
        validation_report="",
        last_output="",
        checklist=Checklist("sample-role", MigrationCategory),
        aap_config_spec=spec,
    )


def spec() -> AAPConfigSpec:
    return AAPConfigSpec(
        project_id="stable-id",
        project_name="Example project",
        organization="Example org",
        target_repository_url="https://git.example/project.git",
        target_branch="main",
        scm_credential_name="Example SCM",
        execution_environment_name="Example EE",
    )


def write_generated_project_files(state: ExportState) -> None:
    state.layout.project_path.mkdir(parents=True)
    state.layout.role_path.mkdir(parents=True)
    state.layout.run_playbook_path.parent.mkdir(parents=True, exist_ok=True)
    state.layout.run_playbook_path.write_text("- name: Run role\n")
    inventory_path = state.layout.project_path / "inventory" / "hosts.yml"
    inventory_path.parent.mkdir(parents=True, exist_ok=True)
    inventory_path.write_text("all:\n  hosts: {}\n")


def test_generator_writes_expected_documents(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    state = create_state(tmp_path, spec())
    write_generated_project_files(state)

    result = AAPConfigAsCodeGenerator.from_state(state).generate()

    assert result.changed
    project_path = state.layout.role_path / "aap-configuration/controller_projects.yml"
    template_path = (
        state.layout.role_path / "aap-configuration/controller_job_templates.yml"
    )
    inventory_path = (
        state.layout.role_path / "aap-configuration/controller_inventories.yml"
    )
    inventory_source_path = (
        state.layout.role_path / "aap-configuration/controller_inventory_sources.yml"
    )
    project = yaml.safe_load(project_path.read_text())["controller_projects"][0]
    template = yaml.safe_load(template_path.read_text())["controller_templates"][0]
    inventory = yaml.safe_load(inventory_path.read_text())["controller_inventories"][0]
    inventory_source = yaml.safe_load(inventory_source_path.read_text())[
        "controller_inventory_sources"
    ][0]
    assert project["scm_url"] == "https://git.example/project.git"
    assert project["scm_credential"] == "Example SCM"
    assert template["name"] == "stable-id_sample_role"
    assert template["playbook"] == "ansible/run_sample_role.yml"
    assert template["project"] == "Example project"
    assert template["inventory"] == "stable-id_inventory"
    assert template["execution_environment"] == "Example EE"
    assert inventory["name"] == "stable-id_inventory"
    assert inventory["organization"] == "Example org"
    assert inventory_source["inventory"] == "stable-id_inventory"
    assert inventory_source["source"] == "scm"
    assert inventory_source["source_project"] == "Example project"
    assert inventory_source["source_path"] == "ansible/inventory/hosts.yml"
    assert len(result.files) == 4
    assert "credentials" not in template


def test_execution_environment_is_omitted_when_not_supplied(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    state = create_state(
        tmp_path,
        spec().model_copy(update={"execution_environment_name": None}),
    )
    write_generated_project_files(state)

    AAPConfigAsCodeGenerator.from_state(state).generate()

    template_path = (
        state.layout.role_path / "aap-configuration/controller_job_templates.yml"
    )
    template = yaml.safe_load(template_path.read_text())["controller_templates"][0]
    assert "execution_environment" not in template


def test_generator_is_idempotent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    state = create_state(tmp_path, spec())
    write_generated_project_files(state)
    generator = AAPConfigAsCodeGenerator.from_state(state)

    first = generator.generate()
    second = generator.generate()

    assert first.changed
    assert not second.changed
    assert {item.status for item in second.files} == {"unchanged"}


def test_molecule_phase_routes_to_aap_generation_before_validation(tmp_path):
    state = create_state(tmp_path, spec())

    result = ToAnsibleSubagent._check_failure_after_agent(
        object.__new__(ToAnsibleSubagent), state
    )

    assert result == "generate_aap_config"


def test_workflow_node_generates_after_molecule(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    state = create_state(tmp_path, spec())
    write_generated_project_files(state)
    orchestrator = object.__new__(ToAnsibleSubagent)

    result = orchestrator._generate_aap_config(state)

    assert not result.failed
    assert result.current_phase == MigrationPhase.GENERATING_AAP_CONFIG
    assert result.aap_config_spec is not None


def test_workflow_node_advances_when_aap_generation_is_disabled(tmp_path, capsys):
    state = create_state(tmp_path, spec())
    state = state.update(aap_config_spec=None)
    orchestrator = object.__new__(ToAnsibleSubagent)

    result = orchestrator._generate_aap_config(state)

    assert result.current_phase == MigrationPhase.GENERATING_AAP_CONFIG
    assert "Skipping AAP Config-as-Code generation" in capsys.readouterr().out


def test_missing_playbook_fails_generation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    state = create_state(tmp_path, spec())
    state.layout.project_path.mkdir(parents=True)
    state.layout.role_path.mkdir(parents=True)

    with pytest.raises(ValueError, match="playbook does not exist"):
        AAPConfigAsCodeGenerator.from_state(state).generate()


def test_missing_inventory_fails_generation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    state = create_state(tmp_path, spec())
    state.layout.project_path.mkdir(parents=True)
    state.layout.role_path.mkdir(parents=True)
    state.layout.run_playbook_path.parent.mkdir(parents=True, exist_ok=True)
    state.layout.run_playbook_path.write_text("- name: Run role\n")

    with pytest.raises(ValueError, match="inventory source file does not exist"):
        AAPConfigAsCodeGenerator.from_state(state).generate()


def test_playbook_outside_project_fails_generation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    state = create_state(tmp_path, spec())
    state.layout.project_path.mkdir(parents=True)
    state.layout.role_path.mkdir(parents=True)
    outside_playbook = tmp_path / "outside-run.yml"
    outside_playbook.write_text("- name: Run role\n")
    inventory_path = state.layout.project_path / "inventory" / "hosts.yml"
    inventory_path.parent.mkdir(parents=True)
    inventory_path.write_text("all:\n  hosts: {}\n")

    generator = AAPConfigAsCodeGenerator(
        spec(),
        module=state.module,
        project_path=state.layout.project_path,
        role_path=state.layout.role_path,
        run_playbook_path=outside_playbook,
        inventory_path=inventory_path,
    )

    with pytest.raises(ValueError, match="playbook escapes"):
        generator.generate()


def test_inventory_outside_project_fails_generation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    state = create_state(tmp_path, spec())
    state.layout.project_path.mkdir(parents=True)
    state.layout.role_path.mkdir(parents=True)
    state.layout.run_playbook_path.parent.mkdir(parents=True, exist_ok=True)
    state.layout.run_playbook_path.write_text("- name: Run role\n")
    outside_inventory = tmp_path / "outside-hosts.yml"
    outside_inventory.write_text("all:\n  hosts: {}\n")

    generator = AAPConfigAsCodeGenerator(
        spec(),
        module=state.module,
        project_path=state.layout.project_path,
        role_path=state.layout.role_path,
        run_playbook_path=state.layout.run_playbook_path,
        inventory_path=outside_inventory,
    )

    with pytest.raises(ValueError, match="inventory source file escapes"):
        generator.generate()


def test_repository_url_with_embedded_credentials_is_rejected():
    with pytest.raises(ValueError, match="embedded credentials"):
        AAPConfigSpec(
            project_id="id",
            project_name="project",
            organization="org",
            target_repository_url="https://user:password@git.example/project.git",
            target_branch="main",
        )
