from pathlib import Path

import pytest

from src.inputs.bmc.export import BladeLogicExport, ExportObject


def template_export() -> BladeLogicExport:
    template_key = {"templateId": "1", "templateVersionId": "1"}
    group_key = {"crGroupId": "5", "crGroupVersionId": "1"}
    objects = [
        ExportObject(
            "O1783",
            "STemplate",
            template_key
            | group_key
            | {
                "name": "openssl-CVE-2015-1793",
                "description": "https://example.test/openssl-CVE-2015-1793",
            },
            [],
        ),
        ExportObject(
            "O1800",
            "SComplianceJob",
            {"jobId": "2", "jobVersionId": "1", "name": "openssl audit"},
            [],
        ),
        ExportObject(
            "O1801",
            "SJobTemplate",
            {"jobId": "2", "jobVersionId": "1"} | template_key,
            [],
        ),
        ExportObject(
            "O1944",
            "SExtendedObjectClass",
            template_key
            | {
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
            template_key
            | {
                "templatePartId": "1",
                "assetPath": "openssl version",
                "recurse": "true",
            },
            [],
        ),
    ]
    for index in range(4):
        rule_id = str(1951 + index)
        objects.extend(
            [
                ExportObject(
                    f"O{rule_id}",
                    "SComplianceRuleGroupRule",
                    group_key
                    | {
                        "sequenceId": str(index),
                        "complianceRuleId": rule_id,
                        "complianceRuleVersionId": "1",
                    },
                    [],
                ),
                ExportObject(
                    f"R{rule_id}",
                    "SComplianceRule",
                    {
                        "complianceRuleId": rule_id,
                        "complianceRuleVersionId": "1",
                        "name": f"openssl rule {index}",
                        "ruleString": (
                            '"Extended Object Entry:openssl version//*"\n'
                            'openssl does not contain "1.0. version\n'
                            "a missing depot binding is not a missing script"
                        ),
                        "commentedOut": "false",
                        "autoRepair": "false",
                    },
                    [],
                ),
            ]
        )
    return BladeLogicExport(Path("blexport.xml"), "not exported", objects, [])


class TestTemplateCatalog:
    @pytest.fixture
    def export(self) -> BladeLogicExport:
        return template_export()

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
            "  - rule 0: openssl rule 0 (R1951 via O1951; "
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
            Path("blexport.xml"), "DBKey:SJobKeyImpl:2-1", records, []
        )
        lines = export.graph.template_content.format_lines()
        assert lines[1] == "  - rule 2: first (R8 via G2)"
        assert lines[2].endswith("... (+500 chars)")
        assert lines[3] == "  - rule 10: unresolved (membership G10)"

    def test_no_template_bindings(self):
        export = BladeLogicExport(Path("blexport.xml"), "", [], [])
        assert export.graph.template_content.templates == ()
