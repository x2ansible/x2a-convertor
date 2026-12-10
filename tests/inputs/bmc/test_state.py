import pytest
import yaml

from src.inputs.bmc.export import BladeLogicExport
from src.inputs.bmc.specification import InputSpecification
from src.inputs.bmc.state import BMCState


class TestRenderPlan:
    @pytest.fixture
    def narrative(self) -> str:
        return (
            "**TLDR**: A package declares a directory.\n\n## Module Explanation\nModule Explanation body"
            "\n\n## Pre-flight checks:\nNo observable end state on a target."
        )

    def test_appendix_follows_the_narrative(self, tmp_path, narrative):
        path = tmp_path / "blexport.xml"
        path.write_text("<model_object_graph/>")
        state = BMCState(
            path=str(path),
            user_message="",
            export=BladeLogicExport.from_path(path),
            narrative=narrative,
        )
        report = state.render_plan()
        assert narrative in report
        assert report.index("No observable end state") < report.index("## Job Tree")
        assert report.index("## Job Tree") < report.index("## Parameters and Options")

    def test_package_without_scripts_keeps_its_own_entry_and_appendix(
        self, tmp_path, narrative
    ):
        source_dir = tmp_path / "app: #1"
        descriptor = source_dir / "files/pkg/bldeploy.xml"
        descriptor.parent.mkdir(parents=True)
        descriptor.write_text('<BLPACKAGE><DIR Action="Add" Path="/app"/></BLPACKAGE>')
        path = source_dir / "blexport.xml"
        path.write_text("<model_object_graph/>")
        export = BladeLogicExport.from_path(path)
        state = BMCState(
            path=str(path),
            user_message="",
            export=export,
            narrative=narrative,
        )
        report = state.render_plan()
        assert (
            f"# Migration Plan: app: #1\n\n{narrative}\n\n## Job Tree" in report
            and "## Script Walkthroughs" not in report
        )
        opening, metadata, body = report.split("---\n", 2)
        assert not opening and yaml.safe_load(metadata) == {"source-path": str(path)}
        assert body.startswith("\n# Migration Plan:")
        assert report.endswith(InputSpecification.from_export(export).markdown)
