from pathlib import Path
from shutil import copytree

import pytest
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage

from src.inputs.bmc.analyzer import BLExportExpert, BMCSubagent
from src.inputs.bmc.blexport import BlueprintAgent
from src.inputs.bmc.export import BladeLogicExport
from src.inputs.bmc.nsh import NshAnalysis, NshAnalysisService
from src.inputs.bmc.state import BMCState

FIXTURE = Path(__file__).parents[2] / "fixtures/bmc/parameter-job"
ENTITY = '<!DOCTYPE x [<!ENTITY v "private">]>'


class TestBMCWorkflow:
    SUMMARY = (
        "**TLDR**: t\n\n## Service Type and Instances\ns\n\n## Module Explanation\nm\n\n"
        "## Dependencies\nd\n\n## Credentials\nc\n\n## Checks for the Migration\nx"
    )

    @staticmethod
    def stub_plan(monkeypatch, summaries: list[str] | None = None) -> list:
        """Replace the plan writer call; return the message lists it was sent."""
        answers = iter(summaries or [TestBMCWorkflow.SUMMARY])
        calls = []

        def summarize(agent, messages, metrics):
            calls.append(messages)
            return next(answers)

        monkeypatch.setattr(BLExportExpert, "invoke_llm", summarize)
        return calls

    @staticmethod
    def analysis(purpose: str) -> NshAnalysis:
        return NshAnalysis(input_variables=[], purpose=purpose, steps=[])

    @pytest.fixture
    def export_dir(self, tmp_path):
        folder = copytree(FIXTURE, tmp_path / "export")
        (folder / "files/candidate.nsh").write_text("echo helper")
        return folder

    def blueprint_requesting_candidate(self, mapping_query: str = ""):
        def discover(agent, state, messages, metrics, tools):
            tools = {t.name: t for t in tools}
            tools["request_nsh_analysis"].invoke(
                {
                    "bundled_path": "files/candidate.nsh",
                    "object_id": "O3",
                    "reason": "Check helper",
                }
            )
            if mapping_query:
                tools["inspect_mapping"].invoke({"query": mapping_query})
            # No ToolMessages: as if summarization removed them from the history.
            return {"messages": [AIMessage(content="Blueprint handoff.")]}

        return discover

    def test_unreadable_export_fails_before_any_agent_runs(self, tmp_path, monkeypatch):
        (tmp_path / "blexport.xml").write_text(f"{ENTITY}<model_object_graph/>")
        monkeypatch.setattr(
            BlueprintAgent, "invoke_react", lambda *a, **k: pytest.fail("ran agent")
        )
        with pytest.raises(ValueError, match="Cannot read BladeLogic export"):
            BMCSubagent(model=FakeListChatModel(responses=[])).invoke(str(tmp_path), "")

    def test_load_rejects_entities_in_package_descriptors(self, tmp_path):
        descriptor = tmp_path / "files/pkg/bldeploy.xml"
        descriptor.parent.mkdir(parents=True)
        descriptor.write_text(
            f'{ENTITY}<BLPACKAGE><DIR Action="Add" Path="&v;"/></BLPACKAGE>'
        )
        (tmp_path / "blexport.xml").write_text("<model_object_graph/>")
        export = BladeLogicExport.from_path(tmp_path)
        assert "descriptor unreadable" in export.packages[0]
        assert "private" not in export.format_summary()

    def test_load_failure_is_reported_on_state(self, tmp_path):
        state = BMCState(path=str(tmp_path / "missing"), user_message="").load_export()
        assert state.failed and state.export is None
        assert "Cannot read BladeLogic export" in state.failure_reason

    def test_scripts_are_analyzed_one_at_a_time_in_worklist_order(
        self, export_dir, monkeypatch
    ):
        order = []

        def analyze(agent, schema, messages, metrics):
            candidate = "echo helper" in messages[-1]["content"]
            order.append("candidate" if candidate else "bound")
            return self.analysis(
                "Candidate purpose." if candidate else "Bound purpose."
            )

        monkeypatch.setattr(
            BlueprintAgent, "invoke_react", self.blueprint_requesting_candidate()
        )
        monkeypatch.setattr(NshAnalysisService, "invoke_structured", analyze)
        self.stub_plan(monkeypatch)
        report = BMCSubagent(model=FakeListChatModel(responses=[])).invoke(
            str(export_dir), ""
        )
        assert order == ["bound", "candidate"]
        bound = report.index("### NSH script: `files/scripts/report.nsh`")
        candidate = report.index("### Unresolved NSH candidate: `files/candidate.nsh`")
        assert bound < candidate
        assert report.index("Bound purpose.") < report.index("Candidate purpose.")

    def test_failed_script_analysis_stops_before_planning(
        self, export_dir, monkeypatch
    ):
        def analyze(agent, schema, messages, metrics):
            if "echo helper" in messages[-1]["content"]:
                return None
            return self.analysis("Bound purpose.")

        monkeypatch.setattr(
            BlueprintAgent, "invoke_react", self.blueprint_requesting_candidate()
        )
        monkeypatch.setattr(NshAnalysisService, "invoke_structured", analyze)
        monkeypatch.setattr(
            BLExportExpert, "invoke_llm", lambda *a: pytest.fail("planned")
        )
        with pytest.raises(
            ValueError, match=r"NSH analysis failed: files/candidate\.nsh"
        ):
            BMCSubagent(model=FakeListChatModel(responses=[])).invoke(
                str(export_dir), ""
            )

    def test_blank_plan_is_a_failure_not_an_exception_in_the_agent(self, monkeypatch):
        calls = self.stub_plan(monkeypatch, ["  \n "])
        state = BMCState(path=str(FIXTURE), user_message="").load_export()
        result = BLExportExpert(model=FakeListChatModel(responses=[]))(state)
        assert result.failed and "No BladeLogic migration plan" in result.failure_reason
        assert len(calls) == 1

    def test_summary_is_kept_as_written(self, monkeypatch):
        calls = self.stub_plan(monkeypatch, ["## Overview\nfree form"])
        state = BMCState(path=str(FIXTURE), user_message="").load_export()
        result = BLExportExpert(model=FakeListChatModel(responses=[]))(state)
        assert not result.failed and len(calls) == 1
        task = calls[0][-1]["content"]
        assert "**TLDR**: <one paragraph>" in task and "## Pre-flight checks:" in task
        assert "File Structure (copy verbatim" in task and "blexport.xml" in task
        assert result.narrative == "## Overview\nfree form"

    def test_tool_evidence_survives_without_tool_messages(self, monkeypatch):
        monkeypatch.setattr(
            BlueprintAgent,
            "invoke_react",
            self.blueprint_requesting_candidate(mapping_query="O1"),
        )
        state = BMCState(path=str(FIXTURE), user_message="").load_export()
        result = BlueprintAgent(model=FakeListChatModel(responses=[]))(state)
        assert "O1 SNSHScriptJob: mapping candidates" in result.mapping_evidence
        assert "/Operations/Reports" in result.mapping_evidence

    def test_each_blueprint_run_starts_with_fresh_evidence(self, monkeypatch):
        monkeypatch.setattr(
            BlueprintAgent,
            "invoke_react",
            lambda *a, **k: {"messages": [AIMessage(content="Handoff.")]},
        )
        state = BMCState(path=str(FIXTURE), user_message="").load_export()
        state.evidence.record_mapping("stale lookup from an earlier run")
        result = BlueprintAgent(model=FakeListChatModel(responses=[]))(state)
        assert "stale lookup" not in result.mapping_evidence
        assert result.requested_scripts == {}


class TestTypographicPunctuation:
    def test_narrative_is_normalized_to_ascii_punctuation(self, monkeypatch):
        """Character normalization only: content and structure pass through untouched."""
        monkeypatch.setattr(
            BLExportExpert,
            "invoke_llm",
            lambda *args: "## Pre\u2011flight checks:\u2014 run\u00a0the check.",
        )
        state = BMCState(path=str(FIXTURE), user_message="").load_export()
        result = BLExportExpert(model=FakeListChatModel(responses=[]))(state)
        assert not result.failed
        assert result.narrative == "## Pre-flight checks:-- run the check."
