from types import SimpleNamespace

import pytest

from validate_bmc_agents import BMCValidation


class TestValidation:
    @pytest.mark.parametrize(
        ("narrative", "calls", "passes"),
        [
            ("Only target", 1, False),
            ("Only target\n## Parameters and Options\nformat", 1, False),
            ("target and format", 1, False),
            ("target and format in /Operations/Reports", 0, False),
            ("target and format in /Operations/Reports", 1, True),
        ],
    )
    def test_requires_model_evidence_not_appended_inventory(
        self, monkeypatch, narrative, calls, passes
    ):
        def invoke(path, requirements, telemetry):
            metrics = telemetry.get_or_create_agent("BlueprintAgent")
            metrics.tool_calls["inspect_mapping"] = calls
            return narrative + "\n\n## Export evidence\ntarget and format"

        monkeypatch.setattr(
            "validate_bmc_agents.BMCSubagent", lambda: SimpleNamespace(invoke=invoke)
        )
        if passes:
            assert BMCValidation.validate(BMCValidation.DEFAULT, []).startswith(
                narrative
            )
            return
        with pytest.raises(ValueError, match="Workflow evidence checks failed"):
            BMCValidation.validate(BMCValidation.DEFAULT, [])
