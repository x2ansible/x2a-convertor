# Validate Migration Specification

Please validate the following migration specification against the structured analysis results.

## Migration Specification

{specification}

## Structured Analysis Summary

{analysis_summary}

## Configuration Analysis

{configuration_analysis}

The execution summary may abbreviate configuration values; use the configuration analysis
to verify them. Absence from a summary is not a contradiction. If supplied evidence cannot
verify a source-referenced detail, mark it unverified rather than recommending its deletion.
Literal or suspected secret values must be removed from the plan; refer only to their input
names and source locations in feedback, never reproduce the values.

---

**Task**: Review the migration specification and verify it is consistent with the structured analysis. Check for completeness, accuracy, Hiera variable mapping, credential documentation, and any contradictions. Respond with either "VALIDATED:" followed by a summary, or a detailed list of issues found.
