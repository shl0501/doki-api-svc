"""Type vocabulary shared by finite lifecycle capacity lanes."""

from typing import Literal


LifecyclePurpose = Literal["session", "end", "check"]
