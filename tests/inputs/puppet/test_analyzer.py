"""Tests for Puppet analyzer discovery of custom code files."""

from src.inputs.puppet.analyzer import PuppetSubagent
from src.inputs.puppet.models import CustomTypeAnalysis
from src.utils.logging import get_logger
from src.utils.path import Path


class TestAnalyzeCustomTypesDiscovery:
    def test_finds_namespaced_function_files(self, tmp_path):
        """Regression: functions live in lib/puppet/functions/<module>/<fn>.rb."""
        function_dir = tmp_path / "lib" / "puppet" / "functions" / "profile_haproxy"
        function_dir.mkdir(parents=True)
        (function_dir / "http_health_check.rb").write_text("# function")
        type_dir = tmp_path / "lib" / "puppet" / "type"
        type_dir.mkdir(parents=True)
        (type_dir / "fetch_deployment_artifact.rb").write_text("# type")

        subagent = object.__new__(PuppetSubagent)
        subagent._custom_type_service = _fake_custom_type_service  # pyrefly: ignore
        results = subagent._analyze_custom_types(
            Path(str(tmp_path)), get_logger("test")
        )

        found = [result.file_path for result in results]
        assert any("http_health_check.rb" in path for path in found)
        assert any("fetch_deployment_artifact.rb" in path for path in found)
        assert len(results) == 2


def _fake_custom_type_service(file_state):
    return file_state.update(
        result=CustomTypeAnalysis(component_type="function", name="stub")
    )
