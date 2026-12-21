"""Feature endpoints: the user's menu and the administration of features.

* ``GET /v1/me/features`` (approved): keys of the features the user can use.
* ``/v1/admin/features`` (approved administrators): states and per-account
  overrides, every change journaled.

The rule is in ``app/services/features.py``; this router maps its errors to
HTTP: 404 ``feature_not_found`` / ``account_not_found``, 409 ``feature_locked``.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Path, status

from app.dependencies import get_features, require_admin, require_status
from app.schemas.features import (
    ActiveFeature,
    AdminFeatureList,
    AdminFeatureRecord,
    FeatureOverrideRecord,
    FeatureOverrideRequest,
    FeatureStateRequest,
    MyFeaturesResponse,
)
from app.schemas.text import PlainCheck
from app.services.accounts import Account, AccountNotFoundError, AccountStatus
from app.services.features import (
    Feature,
    FeatureLockedError,
    FeatureNotFoundError,
    FeatureOverride,
    FeatureRepository,
    FeatureState,
    is_enabled,
)

router = APIRouter(tags=["features"])
admin_router = APIRouter(prefix="/admin/features", tags=["admin"])

Features = Annotated[FeatureRepository, Depends(get_features)]
Admin = Annotated[Account, Depends(require_admin)]
FeatureKey = Annotated[str, Path(max_length=50), PlainCheck]


def _error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(
        status_code=status_code, detail={"code": code, "message": message}
    )


_NOT_FOUND = (status.HTTP_404_NOT_FOUND, "feature_not_found", "No feature has this key")
_LOCKED = (
    status.HTTP_409_CONFLICT,
    "feature_locked",
    "This feature is a right of the user: it cannot be switched off",
)


@router.get("/me/features")
def read_my_features(
    account: Annotated[Account, Depends(require_status(AccountStatus.APPROVED))],
    features: Features,
) -> MyFeaturesResponse:
    """Return the features the user can use, by key: the front builds its menu."""
    overrides = features.overrides_for(account.user_id)
    return MyFeaturesResponse(
        features=[
            ActiveFeature(
                key=feature.key,
                beta=feature.state is FeatureState.BETA and not feature.locked,
            )
            for feature in features.list_features()
            if is_enabled(feature, account, overrides.get(feature.key))
        ]
    )


def _admin_record(
    feature: Feature, overrides: list[FeatureOverride]
) -> AdminFeatureRecord:
    return AdminFeatureRecord(
        key=feature.key,
        label=feature.label,
        state=feature.state,
        requires=feature.requires,
        locked=feature.locked,
        updated_at=feature.updated_at,
        overrides=[
            FeatureOverrideRecord(user_id=o.user_id, enabled=o.enabled)
            for o in overrides
            if o.feature_key == feature.key
        ],
    )


def _one(features: FeatureRepository, key: str) -> AdminFeatureRecord:
    feature = features.get(key)
    if feature is None:
        raise _error(*_NOT_FOUND)
    return _admin_record(feature, features.list_overrides())


@admin_router.get("")
def list_features(admin: Admin, features: Features) -> AdminFeatureList:
    """Return every feature with its state and its per-account overrides."""
    overrides = features.list_overrides()
    return AdminFeatureList(
        items=[_admin_record(f, overrides) for f in features.list_features()]
    )


@admin_router.put("/{key}")
def set_feature_state(
    key: FeatureKey, body: FeatureStateRequest, admin: Admin, features: Features
) -> AdminFeatureRecord:
    """Change who sees a feature; applies from the next request.

    Journaled as ``feature.update`` (previous and new state). A locked
    feature stays ``all`` (409 ``feature_locked``).
    """
    try:
        features.set_state(key, FeatureState(body.state), actor_id=admin.user_id)
    except FeatureNotFoundError as exc:
        raise _error(*_NOT_FOUND) from exc
    except FeatureLockedError as exc:
        raise _error(*_LOCKED) from exc
    return _one(features, key)


@admin_router.put("/{key}/overrides/{user_id}")
def set_feature_override(
    key: FeatureKey,
    user_id: UUID,
    body: FeatureOverrideRequest,
    admin: Admin,
    features: Features,
) -> AdminFeatureRecord:
    """Open (``enabled: true``) or close a feature for one account.

    The override wins over the state, for approved accounts. Journaled as
    ``feature.override.set``. Not allowed on a locked feature (409).
    """
    try:
        features.set_override(
            key, str(user_id), enabled=body.enabled, actor_id=admin.user_id
        )
    except FeatureNotFoundError as exc:
        raise _error(*_NOT_FOUND) from exc
    except FeatureLockedError as exc:
        raise _error(*_LOCKED) from exc
    except AccountNotFoundError as exc:
        raise _error(
            status.HTTP_404_NOT_FOUND, "account_not_found", "No account for this user"
        ) from exc
    return _one(features, key)


@admin_router.delete(
    "/{key}/overrides/{user_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_feature_override(
    key: FeatureKey, user_id: UUID, admin: Admin, features: Features
) -> None:
    """Remove the exception of one account: the state applies again.

    Safe to repeat (204 even if there was none); only an actual removal is
    journaled (``feature.override.delete``).
    """
    features.delete_override(key, str(user_id), actor_id=admin.user_id)
