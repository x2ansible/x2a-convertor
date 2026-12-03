from pathlib import Path

from src.inputs.bmc.export import BladeLogicExport, ExportObject


class TestSourceReport:
    def test_depot_inputs_do_not_cross_versions(self):
        key = {"depotObjectId": "42", "depotObjectVersionId": "1"}
        objects = [
            ExportObject("D", "SDepotObject", key, []),
            ExportObject("P", "SNshParameter", key, []),
            ExportObject(
                "OtherVersion", "SNshParameter", key | {"depotObjectVersionId": "2"}, []
            ),
            ExportObject(
                "Removed", "SDepotObjectOptionValue", key | {"deleted": "true"}, []
            ),
        ]
        export = BladeLogicExport(Path("blexport.xml"), "", objects, [])
        assert export.inventory.depot_inputs() == [
            "- D (file location unresolved): SNshParameter P"
        ]

    def test_descriptor_actions_without_payloads(self, tmp_path):
        path = Path("files/pkg/bldeploy.xml")
        (tmp_path / path).parent.mkdir(parents=True)
        (tmp_path / path).write_text(
            '<BLPACKAGE><DIR Action="Add" Path="/dir"><FILE Action="Add" Path="/dir/file"/></DIR><EXTERNALCMD ItemId="2"><Cmd>private body</Cmd></EXTERNALCMD></BLPACKAGE>'
        )
        (tmp_path / "blexport.xml").write_text("<model_object_graph/>")
        summary = BladeLogicExport.from_path(tmp_path).format_summary()
        assert (
            str(path) in summary
            and "FILE Add: /dir/file" in summary
            and "EXTERNALCMD declared" in summary
        )
        assert "private body" not in summary
        standalone = BladeLogicExport.from_path(tmp_path / path)
        assert not standalone.objects and "standalone package" in standalone.source_key
        assert "FILE Add: /dir/file" in standalone.format_summary()
