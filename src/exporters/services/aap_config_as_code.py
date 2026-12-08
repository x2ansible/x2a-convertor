"""Deterministic AAP Project and Job Template generation."""

from pathlib import Path
from typing import TYPE_CHECKING, Any

import yaml

from src.exporters.models import (
    AAPConfigFileResult,
    AAPConfigGenerationResult,
    AAPConfigSpec,
)
from src.types import AnsibleModule

if TYPE_CHECKING:
    from src.exporters.state import ExportState

AAP_CONFIG_DIRECTORY = "aap-configuration"


class AAPConfigAsCodeGenerator:
    """Build and write Project and Job Template YAML for one module."""

    def __init__(
        self,
        spec: AAPConfigSpec,
        *,
        module: AnsibleModule,
        project_path: Path,
        role_path: Path,
        run_playbook_path: Path,
        inventory_path: Path,
        job_credential_names: tuple[str, ...] = (),
    ) -> None:
        self.spec = spec
        self.module = module
        self.project_path = project_path.resolve()
        self.role_path = role_path.resolve()
        self.run_playbook_path = run_playbook_path.resolve()
        self.inventory_path = inventory_path.resolve()
        self.job_credential_names = job_credential_names

    @classmethod
    def from_state(cls, state: "ExportState") -> "AAPConfigAsCodeGenerator":
        """Build the generator from immutable migration state."""
        spec = state.aap_config_spec
        if spec is None:
            raise ValueError("AAP configuration spec is missing")
        credentials = (
            state.credential_config.job_credential_names
            if state.credential_config
            else ()
        )
        return cls(
            spec,
            module=state.module,
            project_path=state.layout.project_path,
            role_path=state.layout.role_path,
            run_playbook_path=state.layout.run_playbook_path,
            inventory_path=state.layout.project_path / "inventory" / "hosts.yml",
            job_credential_names=credentials,
        )

    @property
    def normalized_module_name(self) -> str:
        return str(self.module)

    @property
    def module_directory(self) -> Path:
        return self.role_path / AAP_CONFIG_DIRECTORY

    @property
    def playbook(self) -> str:
        """Return the draft playbook path inside the generated Ansible project."""
        return self._draft_path(self.run_playbook_path, "Job Template playbook")

    @property
    def inventory_name(self) -> str:
        return f"{self.spec.project_id}_inventory"

    @property
    def inventory_source_name(self) -> str:
        return f"{self.spec.project_id}_project_inventory"

    @property
    def inventory_source_path(self) -> str:
        """Return the draft inventory path inside the generated Ansible project."""
        return self._draft_path(self.inventory_path, "inventory source file")

    def documents(self) -> list[tuple[Path, dict[str, Any]]]:
        return [
            (
                self.module_directory / "controller_projects.yml",
                self.project_document(),
            ),
            (
                self.module_directory / "controller_inventories.yml",
                self.inventory_document(),
            ),
            (
                self.module_directory / "controller_inventory_sources.yml",
                self.inventory_source_document(),
            ),
            (
                self.module_directory / "controller_job_templates.yml",
                self.job_template_document(),
            ),
        ]

    def project_document(self) -> dict[str, Any]:
        project: dict[str, Any] = {
            "name": self.spec.project_name,
            "organization": self.spec.organization,
            "scm_type": "git",
            "scm_url": self.spec.target_repository_url,
            "scm_branch": self.spec.target_branch,
            "scm_update_on_launch": True,
            "scm_clean": True,
            "scm_delete_on_update": True,
            "update_project": True,
            "wait": True,
        }
        if self.spec.scm_credential_name:
            project["scm_credential"] = self.spec.scm_credential_name
        return {"controller_projects": [project]}

    def inventory_document(self) -> dict[str, Any]:
        return {
            "controller_inventories": [
                {
                    "name": self.inventory_name,
                    "organization": self.spec.organization,
                }
            ]
        }

    def inventory_source_document(self) -> dict[str, Any]:
        return {
            "controller_inventory_sources": [
                {
                    "name": self.inventory_source_name,
                    "inventory": self.inventory_name,
                    "organization": self.spec.organization,
                    "source": "scm",
                    "source_project": self.spec.project_name,
                    "source_path": self.inventory_source_path,
                    "overwrite": True,
                    "update_on_launch": True,
                }
            ]
        }

    def job_template_document(self) -> dict[str, Any]:
        template: dict[str, Any] = {
            "name": f"{self.spec.project_id}_{self.normalized_module_name}",
            "organization": self.spec.organization,
            "project": self.spec.project_name,
            "job_type": "run",
            "playbook": self.playbook,
            "inventory": self.inventory_name,
            "prevent_instance_group_fallback": False,
        }
        if self.spec.execution_environment_name:
            template["execution_environment"] = self.spec.execution_environment_name
        if self.job_credential_names:
            template["credentials"] = list(self.job_credential_names)
        return {"controller_templates": [template]}

    def generate(self) -> AAPConfigGenerationResult:
        """Validate inputs and write all YAML files when their content changes."""
        self._validate_inputs()
        files = [
            self._write_yaml_document(path, document)
            for path, document in self.documents()
        ]
        return AAPConfigGenerationResult(
            module_name=self.normalized_module_name,
            module_directory=self.module_directory,
            changed=any(item.status != "unchanged" for item in files),
            files=files,
        )

    def _validate_inputs(self) -> None:
        if not self.project_path.is_dir():
            raise ValueError(
                f"Ansible project directory does not exist: {self.project_path}"
            )
        if not self.module_directory.is_relative_to(self.project_path):
            raise ValueError("AAP configuration path escapes the Ansible project")
        if not self.run_playbook_path.is_file():
            raise ValueError(
                f"AAP Job Template playbook does not exist: {self.run_playbook_path}"
            )
        if not self.inventory_path.is_file():
            raise ValueError(
                f"AAP inventory source file does not exist: {self.inventory_path}"
            )
        self._draft_path(self.run_playbook_path, "Job Template playbook")
        self._draft_path(self.inventory_path, "inventory source file")

    def _draft_path(self, path: Path, label: str) -> str:
        if not path.is_relative_to(self.project_path):
            raise ValueError(
                f"AAP {label} escapes the generated Ansible project: {path}"
            )
        relative_path = path.relative_to(self.project_path)
        return (self.project_path.name / relative_path).as_posix()

    @staticmethod
    def _write_yaml_document(
        path: Path, document: dict[str, Any]
    ) -> AAPConfigFileResult:
        content = yaml.safe_dump(document, sort_keys=False, explicit_start=True)
        if path.is_file() and path.read_text(encoding="utf-8") == content:
            return AAPConfigFileResult(path=path, status="unchanged")
        status = "updated" if path.exists() else "created"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return AAPConfigFileResult(path=path, status=status)
