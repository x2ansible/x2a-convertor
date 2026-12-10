"""How recorded parameter and option values appear in the rendered plan.

Applies only to the harness-rendered Parameters and Options section. Analysis
prompts always withhold values (see `ExportObject.describe`).
"""

import re
from typing import ClassVar

from src.inputs.bmc.objects import ExportObject


class RecordedValue:
    ABSENT: ClassVar[str] = "absent"
    EMPTY: ClassVar[str] = "empty"
    SECRET: ClassVar[str] = "present (withheld: name suggests a secret)"
    SECRET_NAME: ClassVar[re.Pattern[str]] = re.compile(
        r"(?i)pass(?:word|wd|phrase)?|pwd|secret|token|cred(?:ential)?s?"
        r"|private[_-]?key|api[_-]?key|auth"
    )
    MAX_LENGTH: ClassVar[int] = 300

    @classmethod
    def state(cls, obj: ExportObject, key: str, name: str | None = None) -> str:
        """`absent`, `empty`, the secret marker, or the value as a Markdown code span."""
        if key not in obj.fields:
            return cls.ABSENT
        value = obj.fields[key]
        if not value:
            return cls.EMPTY
        if name and cls.SECRET_NAME.search(name):
            return cls.SECRET
        return cls.literal(value)

    @classmethod
    def is_literal(cls, state: str) -> bool:
        return state.startswith("`")

    @classmethod
    def literal(cls, value: str) -> str:
        """Single-line code span. Table cells must additionally escape `|`."""
        text = value.replace("\r", " ").replace("\n", " ")
        if len(text) > cls.MAX_LENGTH:
            text = f"{text[: cls.MAX_LENGTH]}… (+{len(text) - cls.MAX_LENGTH} chars)"
        fence = "``" if "`" in text else "`"
        pad = " " if fence == "``" or text.startswith(" ") or text.endswith(" ") else ""
        return f"{fence}{pad}{text}{pad}{fence}"
