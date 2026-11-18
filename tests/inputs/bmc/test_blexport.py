import json
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage

from eloy_test_bleexport import BlueprintDemo
from src.inputs.bmc.analyzer import BMCSubagent
from src.inputs.bmc.blexport import BlueprintAgent
from src.inputs.bmc.doc_tool import BLExportDocTool
from src.inputs.bmc.export import BladeLogicExport, ExportObject
from src.inputs.bmc.inspect_tool import InspectExportTool
from src.middleware.goal_validation import GoalValidationMiddleware


class TestBlueprint:
    def test_contextual_doc_lookup(self):
        tool = BLExportDocTool()
        assert (
            json.loads(tool.invoke({"type": "object", "id": 1}))["name"] == "NSHSCRIPT"
        )
        inferred = json.loads(tool.invoke({"type": "operator", "id": 5}))
        assert (
            inferred["status"] == "inferred"
            and inferred["context"]["objectTypeId"] == 5302
        )
        assert inferred["evidence"]
        assert "unresolved" in tool.invoke({"type": "operator", "id": 999999})

    def test_operator_prompt_uses_synthetic_examples_not_research_paths(self):
        catalog = BLExportDocTool.format_catalog()
        assert "- **2 — name unresolved** (unresolved):" in catalog
        assert "- **5 — OR** (inferred):" in catalog
        operators = catalog.split("### Operators (operatorId)")[1]
        assert "class=SCondition, objectTypeId=5302" in operators
        assert "examples/" not in operators
        for id_ in (1, 2, 4, 5, 108):
            entry = json.loads(
                BLExportDocTool().invoke({"type": "operator", "id": id_})
            )
            assert f"Synthetic example: {entry['synthetic-example']}" in operators
            assert entry["description"] not in operators
            assert entry["evidence"]

    def test_discovery_indexes_runtime_records_instead_of_pinning_them_all(self):
        fixture = Path(__file__).parents[2] / "fixtures/bmc/parameter-job"
        loaded = BladeLogicExport.from_path(fixture)
        fields = {
            "jobId": "11",
            "jobVersionId": "2",
            "depotObjectId": "7",
            "depotObjectVersionId": "1",
            "nshParameterId": "1",
            "value": "not-for-the-model",
        }
        export = replace(
            loaded,
            objects=[
                *loaded.objects,
                *(
                    ExportObject(f"V{i}", "SJobNshParameterValue", fields, [])
                    for i in range(500)
                ),
            ],
        )

        brief = export.format_discovery_brief()
        assert "SJobNshParameterValue=500" in brief and "V499" not in brief
        assert (
            export.entry_object() in brief
            and export.inventory.depot_bindings()[0] in brief
        )
        assert "files/scripts/report.nsh" in brief and "SNshParameter O4" in brief
        assert len(brief) < len(export.format_summary()) // 10
        detail = InspectExportTool(export=export).invoke({"object_id": "V499"})
        assert (
            "V499 SJobNshParameterValue" in detail and "not-for-the-model" not in detail
        )

    @pytest.mark.parametrize("only", [False, True])
    def test_demo_handoff(self, only, monkeypatch, capsys):
        root = (
            Path(__file__).resolve().parents[3] / "examples/UpdateACLPolicyNSHScriptJob"
        )

        def draft(self, state, messages, metrics, tools):
            assert metrics is not None
            task = messages[-1]["content"]
            validator = next(
                m for m in self.middleware() if isinstance(m, GoalValidationMiddleware)
            )
            assert validator.goal_description == self.GOAL and self.GOAL in task
            assert self.get_goal_tools(state) == []
            assert "Expected outcomes" in task
            assert "<document_content>" in task and "SNSHScriptJob" in task
            assert state.export.format_discovery_brief() in task
            assert state.export.format_summary() not in task
            assert "- **1 — NSHSCRIPT**:" in messages[0]["content"]
            assert "### Operators (operatorId)" in messages[0]["content"]
            assert "inspect_mapping" in task and "files/scripts/" in task
            return {"messages": [AIMessage(content="Verify dry-run behavior.")]}

        monkeypatch.setattr("eloy_test_bleexport.setup_logging", lambda: None)
        monkeypatch.setattr(
            "src.base_agent.get_model", lambda: FakeListChatModel(responses=[])
        )
        monkeypatch.setattr(BlueprintAgent, "invoke_react", draft)
        monkeypatch.setattr(
            BMCSubagent, "invoke", lambda *args: "# Migration Plan: demo"
        )
        monkeypatch.setattr(
            sys, "argv", ["demo", str(root)] + (["--blueprint-only"] if only else [])
        )
        BlueprintDemo.run()
        report = capsys.readouterr().out
        if only:
            assert (
                "Parameters and Options" in report
                and "Verify dry-run behavior" in report
            )
            return
        assert "# Migration Plan: demo" in report
