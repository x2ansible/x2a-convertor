"""Pydantic models shared by the export workflow."""

from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AAPConfigSpec(BaseModel):
    """AAP inputs that do not depend on generated filesystem layout."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    project_id: str = Field(min_length=1)
    project_name: str = Field(min_length=1)
    organization: str = Field(min_length=1)
    target_repository_url: str = Field(min_length=1)
    target_branch: str = Field(min_length=1)
    scm_credential_name: str | None = None
    execution_environment_name: str | None = None

    @field_validator("target_repository_url")
    @classmethod
    def validate_repository_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.username is not None or parsed.password is not None:
            raise ValueError("repository URL must not contain embedded credentials")
        return value


class AAPConfigFileResult(BaseModel):
    """Write status for one generated configuration file."""

    path: Path
    status: Literal["created", "updated", "unchanged"]


class AAPConfigGenerationResult(BaseModel):
    """Result returned after generating one module's AAP configuration."""

    module_name: str
    module_directory: Path
    changed: bool
    files: list[AAPConfigFileResult]
