from pathlib import Path
from typing import ClassVar

from src.inputs.bmc.export import BladeLogicExport
from src.inputs.bmc.objects import ExportObject


class TestScriptParameters:
    JOB: ClassVar[dict[str, str]] = {"jobId": "5", "jobVersionId": "1"}
    PARAM: ClassVar[dict[str, str]] = {
        "depotObjectId": "8",
        "depotObjectVersionId": "1",
        "nshParameterId": "1",
    }

    def export(self, *objects: ExportObject) -> BladeLogicExport:
        return BladeLogicExport(Path("blexport.xml"), "", list(objects), [])

    def test_runtime_records_resolve_to_their_unique_definition(self):
        export = self.export(
            ExportObject("Job", "SNSHScriptJob", self.JOB | {"name": "Inventory"}, []),
            ExportObject(
                "P", "SNshParameter", self.PARAM | {"parameterName": "target"}, []
            ),
            ExportObject("R", "SJobNshParamRuntime", self.JOB | self.PARAM, []),
            ExportObject("V", "SJobNshParameterValue", self.JOB | self.PARAM, []),
        )
        [job] = export.parameters.job_inputs
        [item] = job.inputs
        assert job.job is not None and job.job.oid == "Job"
        assert [r.oid for r in item.records] == ["R", "V"]
        assert item.definition is not None and item.definition.oid == "P"

    def test_summary_and_specification_agree_on_deleted_records(self):
        export = self.export(
            ExportObject(
                "P", "SNshParameter", self.PARAM | {"parameterName": "target"}, []
            ),
            ExportObject("Live", "SJobNshParameterValue", self.JOB | self.PARAM, []),
            ExportObject(
                "Gone",
                "SJobNshParameterValue",
                self.JOB | self.PARAM | {"deleted": "true"},
                [],
            ),
        )
        bindings = export.inventory.parameter_bindings()
        assert bindings == ["- Job 5 version 1: SJobNshParameterValue Live → P target"]
        assert (
            "Gone" not in export.format_summary().split("Parameter runtime records")[1]
        )

    def test_definitions_group_by_depot_and_sort_by_numeric_index(self):
        depot = {"depotObjectId": "8", "depotObjectVersionId": "1"}
        export = self.export(
            ExportObject("D", "SDepotObject", depot, []),
            ExportObject("P10", "SNshParameter", depot | {"nshIndex": "10"}, []),
            ExportObject("P2", "SNshParameter", depot | {"nshIndex": "2"}, []),
            ExportObject("Px", "SNshParameter", depot | {"nshIndex": "x"}, []),
            ExportObject("Other", "SNshParameter", {"depotObjectId": "9"}, []),
        )
        first, second = export.parameters.definitions
        assert [d.oid for d in first.definitions] == ["P2", "P10", "Px"]
        assert first.depot is not None and first.depot.oid == "D"
        assert [d.oid for d in second.definitions] == ["Other"] and second.depot is None
