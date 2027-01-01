"""Reference lists shared by the site and the mobile application.

The same answer for everyone: no personal data, no feature to open.
"""

from fastapi import APIRouter, Depends

from app.dependencies import require_status
from app.schemas.reference import SportFamilyItem, SportItem, SportsReference
from app.services.accounts import AccountStatus
from app.services.sports import sport_families, sports

router = APIRouter(
    prefix="/reference",
    tags=["reference"],
    dependencies=[Depends(require_status(AccountStatus.APPROVED))],
)


@router.get("/sports", summary="Sports a workout can have")
def read_sports() -> SportsReference:
    """List the sports and their families, in display order.

    The codes never change; the labels and the colours come from cardiolab.
    """
    return SportsReference(
        families=[
            SportFamilyItem(code=code, label_fr=label_fr, label_en=label_en)
            for code, label_en, label_fr in sport_families()
        ],
        sports=[
            SportItem(
                code=sport.code,
                label_fr=sport.label_fr,
                label_en=sport.label_en,
                family=sport.family,
                color=sport.color,
            )
            for sport in sports()
        ],
    )
