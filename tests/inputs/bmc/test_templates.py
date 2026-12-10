from pathlib import Path

import pytest

from src.inputs.bmc.export import BladeLogicExport, ExportObject


@pytest.fixture
def export() -> BladeLogicExport:
    rule_text = '"Extended Object Entry:openssl version//*"\n' + "\n".join(
        f'check {i} does not contain "1.0.' for i in range(4)
    )
    objects = [
        ExportObject(
            "J1",
            "SNSHScriptJob",
            {"jobId": "2", "jobVersionId": "1", "name": "openssl"},
            [],
        ),
        ExportObject(
            "T1",
            "STemplate",
            {
                "templateId": "1",
                "templateVersionId": "1",
                "crGroupId": "5",
                "crGroupVersionId": "1",
                "name": "openssl-CVE-2015-1793",
                "description": "https://example.invalid/openssl-CVE-2015-1793",
            },
            [],
        ),
        ExportObject(
            "J2",
            "SNSHScriptJob",
            {"jobId": "3", "jobVersionId": "1", "name": "openssl-check"},
            [],
        ),
        ExportObject(
            "JT1",
            "SJobTemplate",
            {
                "jobId": "2",
                "jobVersionId": "1",
                "templateId": "1",
                "templateVersionId": "1",
            },
            [],
        ),
        ExportObject(
            "JT2",
            "SJobTemplate",
            {
                "jobId": "3",
                "jobVersionId": "1",
                "templateId": "1",
                "templateVersionId": "1",
            },
            [],
        ),
        ExportObject(
            "O1944",
            "SExtendedObjectClass",
            {
                "templateId": "1",
                "templateVersionId": "1",
                "name": "openssl version",
                "execScript": "openssl version",
                "remoteExecute": "true",
                "osId": "3",
            },
            [],
        ),
        ExportObject(
            "O1931",
            "STemplatePart",
            {
                "templateId": "1",
                "templateVersionId": "1",
                "templatePartId": "1",
                "assetPath": "openssl version",
                "recurse": "true",
            },
            [],
        ),
        ExportObject(
            "O1950",
            "SComplianceRuleGroupRule",
            {
                "crGroupId": "5",
                "crGroupVersionId": "1",
                "complianceRuleId": "7",
                "complianceRuleVersionId": "1",
                "sequenceId": "0",
            },
            [],
        ),
        ExportObject(
            "O1951",
            "SComplianceRule",
            {
                "complianceRuleId": "7",
                "complianceRuleVersionId": "1",
                "name": "cve-2015-1793",
                "commentedOut": "false",
                "autoRepair": "false",
                "ruleString": rule_text,
            },
            [],
        ),
    ]
    return BladeLogicExport(Path("blexport.xml"), "", objects, [])


class TestTemplateCatalog:
    def test_shared_template_is_listed_once_with_command_part_and_rule(self, export):
        (content,) = export.graph.template_content.templates
        assert content.template.oid == "T1"
        lines = content.format_lines()
        assert lines[0].startswith("- Template openssl-CVE-2015-1793 (T1): https://")
        assert any(
            "extended object openssl version (O1944): command `openssl version` (remoteExecute=true, osId=3)"
            in line
            for line in lines
        )
        assert any(
            "part 1 (O1931): asset path `openssl version` (recurse=true)" in line
            for line in lines
        )
        assert (
            "rule 0: cve-2015-1793 (O1951 via O1950; commentedOut=false, autoRepair=false)"
            in lines[3]
        )
        assert sum('does not contain "1.0.' in line for line in lines) == 4

    def test_plan_section_fences_rule_strings(self, export):
        section = export.graph.template_content.format_section()
        assert "### Template openssl-CVE-2015-1793 (T1)" in section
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
        export = BladeLogicExport(Path("blexport.xml"), "", records, [])
        lines = export.graph.template_content.format_lines()
        assert lines[1] == "  - rule 2: first (R8 via G2)"
        assert lines[2].endswith("... (+500 chars)")
        assert lines[3] == "  - rule 10: unresolved (membership G10)"

    def test_no_template_bindings(self):
        export = BladeLogicExport(Path("blexport.xml"), "", [], [])
        assert export.graph.template_content.templates == ()
