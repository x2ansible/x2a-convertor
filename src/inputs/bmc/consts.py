"""BladeLogic export vocabulary: file names, XML object classes, field names and key prefixes.

These names are defined by the BladeLogic export formats (`blexport.xml`, `bldeploy.xml`,
`mapping.xml`). Members are `StrEnum`s, so they compare and hash like the raw strings read
from XML and can be used directly as dict keys and in f-strings.
"""

from enum import StrEnum


class ExportFile(StrEnum):
    MANIFEST = "blexport.xml"
    MAPPING = "mapping.xml"
    PACKAGE = "bldeploy.xml"
    PACKAGE_ALT = "bledeploy.xml"
    FILES_DIR = "files"

    @classmethod
    def package_descriptors(cls) -> frozenset[str]:
        return frozenset({cls.PACKAGE, cls.PACKAGE_ALT})


class ObjectClass(StrEnum):
    """The `class` attribute of an exported object record."""

    BATCH_JOB = "SBatchJob"
    BATCH_JOB_JOB = "SBatchJobJob"
    JOB_DEPOT_OBJECT = "SJobDepotObject"
    DEPOT_OBJECT = "SDepotObject"
    DEPOT_OBJECT_LOCATION = "SDepotObjectLocation"
    DEPOT_OBJECT_OPTION_VALUE = "SDepotObjectOptionValue"
    FILE_LOCATION = "SFileLocation"
    NSH_PARAMETER = "SNshParameter"
    JOB_NSH_PARAM_RUNTIME = "SJobNshParamRuntime"
    JOB_NSH_PARAMETER_VALUE = "SJobNshParameterValue"
    JOB_OPTION_VALUE = "SJobOptionValue"
    EXTENDED_OBJECT_CLASS = "SExtendedObjectClass"
    JOB_TEMPLATE = "SJobTemplate"
    TEMPLATE = "STemplate"
    TEMPLATE_PART = "STemplatePart"
    COMPLIANCE_RULE_GROUP_RULE = "SComplianceRuleGroupRule"
    COMPLIANCE_RULE = "SComplianceRule"

    # Classes ending in this suffix are jobs, except the batch membership link.
    JOB_SUFFIX = "Job"


class KeyPrefix(StrEnum):
    """Prefix of a versioned key: `{prefix}Id` + `{prefix}VersionId`."""

    JOB = "job"
    BATCH_JOB = "batchJob"
    DEPOT_OBJECT = "depotObject"
    TEMPLATE = "template"
    CR_GROUP = "crGroup"
    COMPLIANCE_RULE = "complianceRule"

    @property
    def id_field(self) -> str:
        return f"{self}Id"

    @property
    def version_field(self) -> str:
        return f"{self}VersionId"


class ExportField(StrEnum):
    """Field names inside an exported object record."""

    # Descriptive
    NAME = "name"
    RELATIVE_PATH = "relativePath"
    PARAMETER_NAME = "parameterName"
    COMMAND_ARGUMENT = "commandArgument"
    PARAMETER_FLAGS = "parameterFlags"
    NSH_INDEX = "nshIndex"
    INHERITED = "inherited"
    SKIP_FLAG = "skipFlag"
    SKIP_VALUE = "skipValue"
    DELETED = "deleted"
    SEQUENCE_ID = "sequenceId"
    CRON_EXPRESSION = "cronExpression"
    TIME_ZONE = "timeZone"
    SCHEDULE_TYPE = "scheduleType"
    START_TIME = "startTime"
    END_TIME = "endTime"
    ENABLED = "enabled"
    # Join keys
    JOB_ID = "jobId"
    JOB_VERSION_ID = "jobVersionId"
    BATCH_JOB_ID = "batchJobId"
    BATCH_JOB_VERSION_ID = "batchJobVersionId"
    DEPOT_OBJECT_ID = "depotObjectId"
    DEPOT_OBJECT_VERSION_ID = "depotObjectVersionId"
    NSH_PARAMETER_ID = "nshParameterId"
    FILE_LOCATION_ID = "fileLocationId"
    OPTION_ID = "optionId"
    PROPERTY_ID = "propertyId"
    BL_VALUE_ID = "blValueId"
    INSTANCE_VALUE_ID = "instanceValueId"
    OBJECT_TYPE_ID = "objectTypeId"
    GROUP_ID = "groupId"
    OPERATOR_ID = "operatorId"
    EXTENDED_OBJECT_CLASS_ID = "extendedObjectClassId"
    TEMPLATE_ID = "templateId"
    TEMPLATE_VERSION_ID = "templateVersionId"
    TEMPLATE_PART_ID = "templatePartId"
    # Template content: what a template collects and the rules it evaluates
    DESCRIPTION = "description"
    EXEC_SCRIPT = "execScript"
    REMOTE_EXECUTE = "remoteExecute"
    OS_ID = "osId"
    ASSET_PATH = "assetPath"
    RECURSE = "recurse"
    RULE_STRING = "ruleString"
    AUTO_REPAIR = "autoRepair"
    COMMENTED_OUT = "commentedOut"
    # Recorded values (withheld from prompts)
    VALUE = "value"
    OPTION_VALUE = "optionValue"
    DEFAULT_VALUE = "defaultValue"


class FieldValue(StrEnum):
    TRUE = "true"
    FALSE = "false"


class SourceKeyFamily(StrEnum):
    """The class segment of `source_key`, e.g. `DBKey:SJobKeyImpl:11-2`."""

    PREFIX = "DBKey"
    JOB = "SJobKeyImpl"
    JOB_MODEL = "SJobModelKeyImpl"
    DEPOT_OBJECT = "SDepotObjectKeyImpl"
    DEPOT_OBJECT_MODEL = "SDepotObjectModelKeyImpl"
    EXTENDED_CLASS = "SExtendedObjectClassKeyImpl"


class MappingElement(StrEnum):
    """Row elements in `mapping.xml`."""

    GROUPED_OBJECT = "grouped_object_mapping"
    GRAMMAR = "grammar_mapping"
    # `MappingRow.source_type` used for grammar rows.
    GRAMMAR_TYPE = "grammar"
