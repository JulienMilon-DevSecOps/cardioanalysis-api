"""Response models of the reference lists."""

from pydantic import BaseModel, Field


class SportFamilyItem(BaseModel):
    """Group of sports, for the headings of a list."""

    code: str = Field(description="Stable code")
    label_fr: str = Field(description="French label")
    label_en: str = Field(description="English label")


class SportItem(BaseModel):
    """One sport; its code is the one stored with a workout."""

    code: str = Field(description="Stable code, to send with a workout")
    label_fr: str = Field(description="French label")
    label_en: str = Field(description="English label")
    family: str = Field(description="Code of one of the `families`")
    color: str = Field(description="Colour of the charts, `#rrggbb`")


class SportsReference(BaseModel):
    """Sports known to the API, in display order."""

    families: list[SportFamilyItem]
    sports: list[SportItem] = Field(description="`other` is always the last one")
