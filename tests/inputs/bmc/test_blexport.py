import json
from dataclasses import replace
from pathlib import Path

from src.inputs.bmc.doc_tool import BLExportDocTool
from src.inputs.bmc.export import BladeLogicExport, ExportObject
from src.inputs.bmc.inspect_tool import InspectExportTool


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

