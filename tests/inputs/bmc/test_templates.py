from pathlib import Path

import pytest

from src.inputs.bmc.export import BladeLogicExport, ExportObject

OPENSSL = (
    Path(__file__).parents[3]
    / "examples/openssl-CVE-2015-1793-dc-8.5.01.260_jobs_and_template"
    / "openssl-CVE-2015-1793-dc"
)


class TestTemplateCatalog:
    @pytest.fixture
    def export(self) -> BladeLogicExport:
        return BladeLogicExport.from_path(OPENSSL)

    def test_shared_template_is_listed_once_with_command_part_and_rule(self, export):
        (content,) = export.graph.template_content.templates
        assert content.template.oid == "O1783"
        lines = content.format_lines()
        assert lines[0].startswith("- Template openssl-CVE-2015-1793 (O1783): https://")
        assert (
            "  - extended object openssl version (O1944): command `openssl version` "
            "(remoteExecute=true, osId=3)" in lines
        )
        assert (
            "  - part 1 (O1931): asset path `openssl version` (recurse=true)" in lines
        )
        assert (
            "  - rule 0: cve-2015-1793 (O1951 via O1950; "
            "commentedOut=false, autoRepair=false)" in lines
        )
        assert sum('does not contain "1.0.' in line for line in lines) == 4

    def test_plan_section_fences_rule_strings(self, export):
        section = export.graph.template_content.format_section()
        assert "### Template openssl-CVE-2015-1793 (O1783)" in section
        assert '```text\n"Extended Object Entry:openssl version//*"' in section
        assert "a missing depot binding is not a missing script" in section

    def test_inventory_hands_template_content_to_agents(self, export):
        assert "command `openssl version`" in export.format_summary()
        assert "command `openssl version`" in export.format_discovery_brief()

    def test_rules_follow_group_sequence_and_unresolved_rules_stay_visible(self):
        template = {"templateId": "1", "templateVersionId": "1"}
        group = {"crGroupId": "5", "crGroupVersionId": "1"}
        job = {"jobId": "2", "jobVersionId": "1"}

        def member(seq: str, rule: str) -> ExportObject:
            fields = group | {
                "sequenceId": seq,
                "complianceRuleId": rule,
                "complianceRuleVersionId": "1",
            }
            return ExportObject(f"G{seq}", "SComplianceRuleGroupRule", fields, [])

        records = [
            ExportObject("T", "STemplate", template | group | {"name": "t"}, []),
            ExportObject("J", "SComplianceJob", job | {"name": "c"}, []),
            ExportObject("JT", "SJobTemplate", job | template, []),
            member("10", "7"),
            member("2", "8"),
            ExportObject(
                "R8",
                "SComplianceRule",
                {
                    "complianceRuleId": "8",
                    "complianceRuleVersionId": "1",
                    "name": "first",
                    "ruleString": "x" * 2500,
                },
                [],
            ),
        ]
        export = BladeLogicExport(
            Path("blexport.xml"),
            "DBKey:SJobKeyImpl:2-1",
            records,
            [],
        )
        lines = export.graph.template_content.format_lines()
        assert lines[1] == "  - rule 2: first (R8 via G2)"
        assert lines[2].endswith("... (+500 chars)")
        assert lines[3] == "  - rule 10: unresolved (membership G10)"

    def test_no_template_bindings(self):
        export = BladeLogicExport(Path("blexport.xml"), "", [], [])
        assert export.graph.template_content.templates == ()
