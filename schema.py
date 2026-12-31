from typing import Literal

from pydantic import BaseModel, ConfigDict


class Strict(BaseModel):
    # strict: no type coercion. extra="forbid": no unknown fields.
    model_config = ConfigDict(strict=True, extra="forbid")


class Medication(Strict):
    name: str
    dose: str | None
    status: Literal["active", "stopped", "prescribed", "uncertain"]


class Extraction(Strict):
    symptoms: list[str]
    medications: list[Medication]
    allergies_or_warnings: list[str]
    follow_up_actions: list[str]
    uncertainty_flags: list[str]
