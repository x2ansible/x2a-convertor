from langchain_core.language_models.fake_chat_models import FakeListChatModel

from src.inputs.bmc.blexport import BlueprintAgent
from src.inputs.bmc.export import BladeLogicExport
from src.inputs.bmc.state import BMCState


class TestExportFileTools:
    def test_blueprint_can_query_evidence_but_not_the_filesystem(self, tmp_path):
        (tmp_path / "blexport.xml").write_text("<model_object_graph/>")
        export = BladeLogicExport.from_path(tmp_path)
        state = BMCState(path=str(tmp_path), user_message="", export=export)
        agent = BlueprintAgent(model=FakeListChatModel(responses=[]))
        tools = {tool.name: tool for tool in agent._get_tools(state)}
        assert set(tools) == {
            "blexport_doc",
            "inspect_export",
            "inspect_mapping",
            "request_nsh_analysis",
        }
        assert tools["inspect_export"].invoke({}) == export.format_summary()
        assert "No readable regular companion mapping.xml" in tools[
            "inspect_mapping"
        ].invoke({})
