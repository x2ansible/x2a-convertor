"""Source attribution shared by standalone plans and the analyze workflow."""

import yaml


class MigrationPlanHeader:
    @staticmethod
    def prepend(path: str, content: str) -> str:
        metadata = yaml.safe_dump({"source-path": path}, allow_unicode=True)
        header = f"---\n{metadata}---\n\n"
        return content if content.startswith(header) else header + content
