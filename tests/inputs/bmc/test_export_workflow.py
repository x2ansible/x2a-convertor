from dataclasses import replace
from pathlib import Path
from shutil import copytree

import pytest
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage, ToolMessage

from src.inputs.bmc.analyzer import BLExportExpert, BMCSubagent
from src.inputs.bmc.blexport import BlueprintAgent
from src.inputs.bmc.export import BladeLogicExport, ExportObject
from src.inputs.bmc.inspect_tool import InspectExportTool
from src.inputs.bmc.nsh import NshAnalysis, NshAnalysisService
from src.types.telemetry import Telemetry


class TestExportWorkflow:
    def test_property_override_exposes_join_keys_not_payload(self):
        fields = {
            "propertyId": "1004000",
            "blValueId": "123",
            "instanceValueId": "456",
            "inherited": "false",
            "overriddenValue": "private-value",
        }
        record = ExportObject(
            "O4", "SPropertySetInstanceOverriddenValueMap", fields, []
        )
        detail = record.describe()
        assert all(
            f"{key}={value}" in detail
            for key, value in fields.items()
            if key != "overriddenValue"
        )
        assert "private-value" not in detail

    def test_recorded_value_points_to_the_rendered_section(self):
        record = ExportObject(
            "O5", "SJobOptionValue", {"optionId": "250", "optionValue": "Y"}, []
        )
        detail = record.describe()
        assert "optionValue=<recorded; shown in Parameters and Options>" in detail
        assert "=Y" not in detail and "withheld" not in detail

    def test_nested_export_and_static_script_to_plan(self, tmp_path, monkeypatch):
        fixture = Path(__file__).parents[2] / "fixtures/bmc/parameter-job"
        folder = copytree(fixture, tmp_path / "nested")
        (folder / "files/unused.nsh").write_text("never-send-this-source")
        (folder / "files/candidate.nsh").write_text("echo possible-helper")
        stages = []

        def discover(self, state, messages, metrics, tools):
            stages.append("blueprint")
            assert metrics is not None
            assert state.script_paths == [Path("files/scripts/report.nsh")]
            assert (
                f"<source>{folder / 'blexport.xml'}</source>" in messages[-1]["content"]
            )
            tools = {t.name: t for t in tools}
            request = {"object_id": "O3", "reason": "Check possible helper"}
            queue = tools["request_nsh_analysis"]
            assert "Not an inventoried" in queue.invoke(
                request | {"bundled_path": "../other.nsh"}
            )
            for _ in range(2):
                assert "Queued" in queue.invoke(
                    request | {"bundled_path": "files/candidate.nsh"}
                )
            placement = tools["inspect_mapping"].invoke({"query": "O1"})
            return {
                "messages": [
                    ToolMessage(
                        name="inspect_mapping", content=placement, tool_call_id="m1"
                    ),
                    AIMessage(content="Verify the Inventory report."),
                ]
            }

        def analyze(self, schema, messages, metrics):
            stages.append("NSH")
            task = messages[-1]["content"]
            assert metrics is not None and "Verify the Inventory report" in task
            assert "never-send-this-source" not in task
            if "possible-helper" in task:
                assert (
                    "execution binding unresolved" in task
                    and "Check possible helper" in task
                )
            else:
                assert '2: target="$1"' in task
            effect = (
                "Print the candidate marker."
                if "possible-helper" in task
                else "Print the caller's target and format."
            )
            return NshAnalysis.model_validate(
                {
                    "purpose": "Print a report",
                    "input_variables": [],
                    "steps": [
                        {
                            "command_name": "echo",
                            "kind": "shell",
                            "activity": "other",
                            "effect": effect,
                            "line": 1 if "possible-helper" in task else 4,
                            "reads": [],
                            "writes": [],
                        }
                    ],
                }
            )

        def summarize(self, messages, metrics):
            stages.append("plan")
            assert metrics is not None
            task = messages[-1]["content"]
            assert "Verify the Inventory report" in task and "Print a report" in task
            assert "O1 SNSHScriptJob: mapping candidates" in task
            assert "/Operations/Reports" in task and '2: target="$1"' in task
            assert "never-send-this-source" not in task
            assert (
                "`files/candidate.nsh` — inspected NSH candidate; execution binding unresolved"
                in task
                and "- `mapping.xml` — import placement" in task
            )
            return "\n\n".join(
                [
                    "**TLDR**: Describe inventory",
                    "## Service Type and Instances",
                    "**Service Type**: Inventory reporting job",
                    "## File Structure",
                    "- `blexport.xml` — exported object graph.",
                    "## Module Explanation",
                    "Run the job configured in the manifest.",
                    "## Dependencies",
                    "NSH",
                    "## Credentials",
                    "Not identified in the export.",
                    "## Checks for the Migration",
                    "Compare reports",
                    "## Pre-flight checks:",
                    '**Local report input:** readable.\n\n```bash\ntest -r "$check_path"\n```',
                ]
            )

        monkeypatch.setattr(BlueprintAgent, "invoke_react", discover)
        monkeypatch.setattr(NshAnalysisService, "invoke_structured", analyze)
        monkeypatch.setattr(BLExportExpert, "invoke_llm", summarize)
        telemetry = Telemetry(phase="analyze")
        agent = BMCSubagent(model=FakeListChatModel(responses=[]))
        report = agent.invoke(str(tmp_path), "Explain", telemetry)
        assert stages == ["blueprint", "NSH", "NSH", "plan"]
        assert set(telemetry.agents) == {
            "BlueprintAgent",
            "NshAnalysisService",
            "BLExportExpert",
        }
        assert report.startswith(
            f"---\nsource-path: {tmp_path}\n---\n\n# Migration Plan: Inventory report\n\n**TLDR**"
        )
        assert [s for s in report.splitlines() if s.startswith("## ")] == [
            "## Service Type and Instances",
            "## File Structure",
            "## Module Explanation",
            "## Dependencies",
            "## Credentials",
            "## Checks for the Migration",
            "## Pre-flight checks:",
            "## Job Tree",
            "## Script Walkthroughs",
            "## Parameters and Options",
        ]
        assert all(s in report for s in ["blexport.xml", "files/scripts/report.nsh"])
        module = report.partition("## Script Walkthroughs")[2].partition(
            "## Parameters and Options"
        )[0]
        preflight = report.partition("## Pre-flight checks:")[2].partition(
            "## Job Tree"
        )[0]
        assert 'test -r "$check_path"' in preflight
        bound, candidate = module.split(
            "### Unresolved NSH candidate: `files/candidate.nsh`"
        )
        assert "### NSH script: `files/scripts/report.nsh`" in bound
        assert "Print the caller's target and format. (`echo`, L4)" in bound
        assert (
            "Static behavior only" in candidate
            and "Print the candidate marker. (`echo`, L1)" in candidate
        )
        assert "Print the candidate marker" not in bound
        assert "unused.nsh" not in report

    @pytest.mark.parametrize("history", [[], [AIMessage(content=" ")]])
    def test_empty_interpretation_is_not_forwarded(
        self, tmp_path, monkeypatch, history
    ):
        (tmp_path / "blexport.xml").write_text("<model_object_graph/>")
        monkeypatch.setattr(
            BlueprintAgent,
            "invoke_react",
            lambda *args, **kwargs: {"messages": history},
        )
        agent = BMCSubagent(model=FakeListChatModel(responses=["Never reached"]))
        with pytest.raises(ValueError, match="No discovery blueprint returned"):
            agent.invoke(str(tmp_path), "")

    def test_inspection_follows_backlinks_and_handles_absent_ids(self):
        graph = BladeLogicExport(
            Path("blexport.xml"),
            "demo",
            [
                ExportObject("O1", "SBatchJob", {}, ["R1:O2"]),
                ExportObject("O2", "SBatchJobJob", {}, []),
            ],
            [],
        )
        assert "O1 (SBatchJob) via R1" in graph.describe_object("O2")
        assert "No object" in graph.describe_object("O999")

    def test_batch_inspection_reuses_redacted_detail_once_per_distinct_id(self):
        fixture = Path(__file__).parents[2] / "fixtures/bmc/parameter-job"
        tool = InspectExportTool(export=BladeLogicExport.from_path(fixture))
        ids = ["O2", "O1", "missing"]
        expected = [tool.invoke({"object_id": oid}) for oid in ids]
        assert tool.invoke({"object_ids": ["O2", *ids]}) == "\n\n".join(expected)
        assert "Choose only one" in tool.invoke(
            {"object_ids": ids, "object_class": "Job"}
        )

    def test_depot_binding_never_matches_by_filename_alone(self):
        job = {"jobId": "11", "jobVersionId": "2"}
        depot = {"depotObjectId": "7", "depotObjectVersionId": "1"}
        objects = [
            ExportObject("O1", "SNSHScriptJob", job, []),
            ExportObject("O2", "SJobDepotObject", job | depot, []),
            ExportObject("O3", "SDepotObject", depot | {"name": "tool"}, []),
            ExportObject(
                "O4", "SDepotObjectLocation", depot | {"fileLocationId": "9"}, []
            ),
            ExportObject(
                "O5",
                "SFileLocation",
                {"fileLocationId": "9", "relativePath": "scripts/tool.nsh"},
                [],
            ),
        ]
        export = BladeLogicExport(
            Path("blexport.xml"),
            "DBKey:SJobKeyImpl:11-2",
            objects,
            [Path("files/other/tool.nsh")],
        )
        assert export.entry_object().startswith("O1 SNSHScriptJob")
        assert export.referenced_scripts() == []
        assert export.inventory.depot_bindings() == [
            "- O1 SNSHScriptJob → O2 → O3 tool: O4 → O5 files/scripts/tool.nsh (not found at exported path)"
        ]

    @pytest.mark.parametrize(
        ("leaf_membership", "expected"),
        [
            ({"jobVersionId": "2"}, [Path("files/scripts/report.nsh")]),
            # Only v2 of job 11 is exported: joined by jobId, so the script is reached.
            ({"jobVersionId": "1"}, [Path("files/scripts/report.nsh")]),
            ({"jobVersionId": "2", "deleted": "true"}, []),
            ({"jobId": "99"}, []),
        ],
        ids=["exact", "other-version", "deleted", "absent-job"],
    )
    def test_script_handoff_through_nested_batches_is_versioned_and_cycle_safe(
        self, leaf_membership, expected
    ):
        fixture = Path(__file__).parents[2] / "fixtures/bmc/parameter-job"
        loaded = BladeLogicExport.from_path(fixture)

        def membership(parent: int, child: int, **fields: str) -> ExportObject:
            keys = {
                "batchJobId": str(parent),
                "batchJobVersionId": "1",
                "jobId": str(child),
                "jobVersionId": "1",
            }
            return ExportObject(f"M{parent}_{child}", "SBatchJobJob", keys | fields, [])

        batches = [
            ExportObject(
                f"J{job}", "SBatchJob", {"jobId": str(job), "jobVersionId": "1"}, []
            )
            for job in [10, 20]
        ]
        export = replace(
            loaded,
            source_key="DBKey:SJobKeyImpl:10-1",
            objects=[
                *loaded.objects,
                membership(10, 20),
                membership(20, 10),
                membership(20, 11, **leaf_membership),
                *batches,
            ],
        )
        assert export.referenced_scripts() == expected

    def test_relationship_schema_explains_both_ends_of_a_link(self):
        fixture = Path(__file__).parents[2] / "fixtures/bmc/parameter-job"
        export = BladeLogicExport.from_path(fixture)
        for oid in ["O1", "O2"]:
            detail = export.describe_object(oid)
            assert "R1 declaration: SJobDepotObject → SNSHScriptJob" in detail
            assert "jobVersionId → jobVersionId" in detail
        assert "R1 declaration" not in export.describe_object("O3")

    def test_ambiguous_exports(self, tmp_path):
        for name in ["a", "b"]:
            (tmp_path / name).mkdir()
            (tmp_path / name / "blexport.xml").touch()
        with pytest.raises(ValueError, match="found 2"):
            BladeLogicExport.from_path(tmp_path)

    def test_membership_uses_version_and_numeric_sequence(self):
        job = ExportObject(
            "O1",
            "SDiscoveryJob",
            {"jobId": "1", "jobVersionId": "2", "name": "scan"},
            [],
        )
        fields = {"batchJobId": "5", "batchJobVersionId": "1", "jobId": "1"}
        batch = BladeLogicExport(
            Path("blexport.xml"),
            "demo",
            [
                job,
                ExportObject(
                    "O2",
                    "SBatchJobJob",
                    fields | {"jobVersionId": "1", "sequenceId": "10"},
                    [],
                ),
                ExportObject(
                    "O3",
                    "SBatchJobJob",
                    fields | {"jobVersionId": "2", "sequenceId": "2"},
                    [],
                ),
            ],
            [],
        )
        first, second = batch.inventory.batch_members()
        assert first.endswith("[2] → SDiscoveryJob scan (O1) via O3")
        assert second.endswith(
            "[10] → SDiscoveryJob scan (O1) via O2 "
            "(membership names v1, export holds only v2: joined by jobId)"
        )
