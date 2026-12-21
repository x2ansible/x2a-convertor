"""Shared conversion decision model for custom code components.

Used by the Chef and Puppet custom code analysis models. The export
prompts match on the exact wording rendered by format_conversion_decision(),
so there must be only one definition of it.
"""

from typing import Literal

from pydantic import BaseModel, Field


class ConversionDecision(BaseModel):
    """Decision on how a custom code component converts to Ansible."""

    conversion_outcome: Literal["existing_modules", "not_convertible"] = Field(
        default="existing_modules",
        description=(
            "Conversion decision for this component: "
            "'existing_modules' when existing Ansible modules (single, combined, or command-wrapping a CLI) reproduce the behavior; "
            "'not_convertible' when the behavior depends on things not visible in the source"
        ),
    )
    flag_reason: str | None = Field(
        default=None,
        description=(
            "Required when conversion_outcome is 'not_convertible': what the conversion depends on that is not "
            "visible in the source, for the automation developer"
        ),
    )

    def format_conversion_decision(self) -> str:
        """Render the conversion decision for inclusion in the migration plan."""
        if self.conversion_outcome == "not_convertible":
            lines = [
                "  Conversion: NOT SAFELY CONVERTIBLE — flagged for developer review"
            ]
            if self.flag_reason:
                lines.append(f"  Reason: {self.flag_reason}")
            return "\n".join(lines)
        return "  Conversion: existing Ansible modules"
