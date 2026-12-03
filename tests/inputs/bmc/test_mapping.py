from pathlib import Path

import pytest
from langchain_core.language_models.fake_chat_models import (
    FakeListChatModel,
    FakeMessagesListChatModel,
)
from langchain_core.messages import AIMessage

from src.inputs.bmc.blexport import BlueprintAgent
from src.inputs.bmc.export import BladeLogicExport, ExportObject
from src.inputs.bmc.mapping import ImportMapping, MappingRow
from src.inputs.bmc.state import BMCState
from src.types.telemetry import Telemetry


class LookupModel(FakeMessagesListChatModel):
    def bind_tools(self, tools, **kwargs):
        return self


class TestMappingLookup:
    def test_agents_can_follow_same_named_job_and_depot_to_distinct_rows(self):
        root = Path("AutoLocate")
        mapping = ImportMapping(
            "mapping.xml: 2 import mapping rows; 0 unsupported entries.",
            [
                MappingRow(
                    "mapping.xml grouped_object_mapping[1]",
                    "NSHSCRIPT",
                    "AutoLocate",
                    "/ZipKits/AutoLocate",
                    "8",
                ),
                MappingRow(
                    "mapping.xml grouped_object_mapping[2]",
                    "NSH_SCRIPT_JOB",
                    "AutoLocate",
                    "/ZipKits/AutoLocate",
                    "9",
                ),
            ],
            parsed=True,
        )
        export = BladeLogicExport(
            Path("blexport.xml"),
            "not exported",
            [
                ExportObject(
                    "O3995",
                    "SNSHScriptJob",
                    {
                        "jobId": "3995",
                        "jobVersionId": "1",
                        "name": "AutoLocate",
                        "objectTypeId": "111",
                        "groupId": "9",
                    },
                    [],
                ),
                ExportObject(
                    "O4015",
                    "SDepotObject",
                    {
                        "depotObjectId": "4015",
                        "depotObjectVersionId": "1",
                        "name": "AutoLocate",
                        "objectTypeId": "1",
                        "groupId": "8",
                    },
                    [],
                ),
            ],
            [],
            mapping=mapping,
        )
        state = BMCState(path=str(root), user_message="", export=export)
        tools = BlueprintAgent(model=FakeListChatModel(responses=[]))._get_tools(state)
        lookup = next(t for t in tools if t.name == "inspect_mapping")
        job = lookup.invoke({"query": "O3995"})
        depot = lookup.invoke({"query": "O4015"})
        assert "grouped_object_mapping[2]: NSH_SCRIPT_JOB AutoLocate" in job
        assert "grouped_object_mapping[1]: NSHSCRIPT AutoLocate" not in job
        assert "grouped_object_mapping[1]: NSHSCRIPT AutoLocate" in depot
        assert "import group /ZipKits/AutoLocate" in depot
        assert "No matching rows" in lookup.invoke({"query": "no-such-name"})
        assert "grouped_object_mapping[2]" in lookup.invoke({"query": "/ZipKits"})

    def test_react_hands_queried_mapping_row_to_writer(self, monkeypatch):
        fixture = Path(__file__).parents[2] / "fixtures/bmc/parameter-job"
        # Isolate the tool loop from the separate goal-grading model conversation.
        monkeypatch.setattr(BlueprintAgent, "GOAL", "")
        model = LookupModel(
            responses=[
                AIMessage(
                    content="",
                    tool_calls=[
                        {
                            "name": "inspect_mapping",
                            "args": {"query": "O1"},
                            "id": "lookup",
                        }
                    ],
                ),
                AIMessage(
                    content="Inventory report is imported into the reports group."
                ),
            ]
        )
        telemetry = Telemetry(phase="analyze")
        state = BlueprintAgent(model=model)(
            BMCState(
                path=str(fixture), user_message="", telemetry=telemetry
            ).load_export()
        )
        assert "O1 SNSHScriptJob: mapping candidates" in state.mapping_evidence
        assert "grouped_object_mapping[1]" in state.mapping_evidence
        assert "/Operations/Reports" in state.mapping_evidence
        assert telemetry.agents["BlueprintAgent"].tool_calls["inspect_mapping"] == 1

    @pytest.mark.parametrize(
        ("content", "status"),
        [
            (None, "No readable"),
            ("<broken>", "unreadable"),
            ("<mapping/>", "0 import mapping rows"),
            ("<unknown/>", "unrecognized root"),
            ("<mapping><other>private</other></mapping>", "1 unsupported"),
            (
                '<!DOCTYPE mapping [<!ENTITY v "private">]><mapping>&v;</mapping>',
                "unreadable",
            ),
        ],
    )
    def test_absent_or_unusable_mapping_does_not_break_discovery(
        self, tmp_path, content, status
    ):
        manifest = tmp_path / "blexport.xml"
        manifest.write_text("<model_object_graph/>")
        if content is not None:
            (tmp_path / "mapping.xml").write_text(content)
        result = BladeLogicExport.from_path(manifest).mapping.lookup()
        assert status in result and "private" not in result

    def test_namespaced_grammar_and_paging(self, tmp_path):
        row = "<grammar_mapping><source_grammar>old.gm</source_grammar><target_grammar>new.gm</target_grammar></grammar_mapping>"
        (tmp_path / "mapping.xml").write_text(
            '<mapping xmlns="urn:test">' + row * 22 + "</mapping>"
        )
        mapping = ImportMapping.from_manifest(tmp_path / "blexport.xml")
        assert "offset=20" in mapping.lookup("OLD.gm")
        page = mapping.lookup("new.gm", offset=20)
        assert (
            "grammar_mapping[21]: source grammar old.gm → import grammar new.gm" in page
        )
        assert "grammar_mapping[1]" not in page and "More matches" not in page

    def test_symlink_and_oversize_mapping_not_read(self, tmp_path):
        manifest = tmp_path / "blexport.xml"
        (tmp_path / "outside").write_text("<mapping/>")
        path = tmp_path / "mapping.xml"
        path.symlink_to(tmp_path / "outside")
        assert not ImportMapping.from_manifest(manifest).parsed
        path.unlink()
        with path.open("wb") as stream:
            stream.truncate(4 * 1024**2 + 1)
        assert "exceeds" in ImportMapping.from_manifest(manifest).status
