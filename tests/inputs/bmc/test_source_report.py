from pathlib import Path

from review_bmc_exports import ReportReview
from src.inputs.bmc.export import BladeLogicExport, ExportObject


class TestSourceReport:
    def test_discovery_counts_package_once(self, tmp_path):
        graph = tmp_path / "a/blexport.xml"
        sidecar = tmp_path / "a/files/blpackages/pkg/bldeploy.xml"
        standalone = tmp_path / "b/bldeploy.xml"
        for path in [graph, sidecar, standalone]:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        assert ReportReview.discover(tmp_path) == [graph, standalone]

    def test_review_existing_file_preserves_it_even_on_revise(
        self, tmp_path, monkeypatch
    ):
        graph = tmp_path / "blexport.xml"
        graph.write_text("<model_object_graph/>")
        report = tmp_path / "manual.md"
        report.write_text("Existing analysis")
        job = ReportReview(graph, tmp_path / "review", report)
        monkeypatch.setattr(
            ReportReview, "ask_glm", lambda *args: "REVISE\nMissing details"
        )
        assert not job.run()
        assert report.read_text() == "Existing analysis"
        assert (job.destination / "glm-review.md").read_text().startswith("REVISE")
        assert "Missing:" in (job.destination / "validation.txt").read_text()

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

    def test_mentioning_script_in_a_summary_is_not_a_walkthrough(self):
        export = BladeLogicExport.from_path(
            Path(__file__).parents[2] / "fixtures/bmc/parameter-job"
        )
        path = "files/scripts/report.nsh"
        report = f"# Migration Plan: Inventory\n## Module Explanation\n1. **Script logic** — {path} prints a report."
        assert ReportReview.check_walkthroughs(report, export) == [
            f"Missing per-script walkthrough: {path}"
        ]

    def test_local_review_requires_scoped_parameters_and_bundled_path(self):
        export = BladeLogicExport(
            Path("blexport.xml"),
            "",
            [ExportObject("P", "SNshParameter", {"parameterName": "TARGETS"}, [])],
            [Path("files/scripts/job.nsh")],
        )
        review = ReportReview(export.path, Path("reports"))
        issues = review.check(
            "## Parameters and Options\nUnknown.\n## Dependencies\nTARGETS", export
        )
        assert "Parameters and Options differs from the XML specification" in issues
        # Unbound bundled scripts are not required in the list of analyzed sources.
        assert "Missing: files/scripts/job.nsh" not in issues
        assert "Missing: ## Pre-flight checks" in issues
        assert "Unknown object ID: O999" in review.check("Invented O999", export)
