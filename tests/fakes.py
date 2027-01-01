"""In-memory stand-ins shared by the unit tests (no database)."""

import smtplib
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime

from cardiolab.database.repository import OrthostaticRecord
from cardiolab.protocols.resting import HRVFeatures
from cardiolab.signals.rr import RRSeries

from app.services.accounts import (
    Account,
    AccountAction,
    AccountExistsError,
    AccountNotFoundError,
    AccountRole,
    AccountStatus,
    LastAdminError,
    RegistrationFullError,
    next_status,
)
from app.services.audit import AuditEntry
from app.services.beta_survey import SurveyResponse
from app.services.consents import ConsentRecord, ConsentType, decide
from app.services.features import (
    Feature,
    FeatureLockedError,
    FeatureNotFoundError,
    FeatureOverride,
    FeatureState,
)
from app.services.keycloak_admin import (
    AuthAdminError,
    AuthAdminUnavailableError,
    IdentityUser,
)
from app.services.mailer import Email, MailerUnavailableError
from app.services.registration import RegistrationSettings, StoredRegistration
from app.services.waitlist import WaitlistEntry


def make_account(
    user_id: str,
    *,
    status: AccountStatus = AccountStatus.APPROVED,
    role: AccountRole = AccountRole.USER,
    display_name: str = "Test",
    created_at: datetime | None = None,
) -> Account:
    """Build an account as the database would return it."""
    return Account(
        user_id=user_id,
        display_name=display_name,
        status=status,
        role=role,
        created_at=created_at or datetime(2026, 11, 3, tzinfo=UTC),
        status_changed_at=None,
        onboarding_completed_at=None,
        last_seen_at=None,
    )


class FakeAuditRepository:
    """Same interface as ``AuditRepository``, backed by a list."""

    def __init__(self) -> None:
        """Start with an empty journal."""
        self.entries: list[AuditEntry] = []

    def add(self, *, actor_id, action: str, target, details: dict) -> None:
        """Append an entry (what the real service does in its transaction)."""
        self.entries.append(
            AuditEntry(
                id=len(self.entries) + 1,
                at=datetime.now(UTC),
                actor_id=actor_id,
                action=action,
                target=target,
                details=details,
            )
        )

    def list_entries(
        self, *, action: str | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[list[AuditEntry], int]:
        """Return a page of entries, newest first, and the total."""
        matching = [e for e in reversed(self.entries) if action in (None, e.action)]
        return matching[offset : offset + limit], len(matching)


class FakeAccountRepository:
    """Same interface as ``AccountRepository``, backed by a dict.

    Status changes use the real transition rules (``next_status``) and are
    journaled in ``self.journal``.
    """

    def __init__(self, *accounts: Account, journal: FakeAuditRepository | None = None):
        """Start with the given accounts and an (optionally shared) journal."""
        self.accounts = {a.user_id: a for a in accounts}
        self.journal = journal or FakeAuditRepository()
        self.touched: list[str] = []
        self.audit_sources: list[str | None] = []
        # order of the erasure steps, shared with FakeHealthData / FakeAuthAdmin
        self.calls: list[str] = []

    def get(self, user_id: str) -> Account | None:
        """Return the account, or ``None``."""
        return self.accounts.get(user_id)

    def list_accounts(self, status: AccountStatus | None = None) -> list[Account]:
        """Return the accounts, optionally of one status."""
        return self.search(status=status, limit=None)[0]

    def search(
        self,
        *,
        status: AccountStatus | None = None,
        q: str | None = None,
        limit: int | None = 50,
        offset: int = 0,
    ) -> tuple[list[Account], int]:
        """Filter like the real search (name anywhere, id prefix), oldest first."""
        found = [
            a
            for a in sorted(
                self.accounts.values(), key=lambda a: (a.created_at, a.user_id)
            )
            if status in (None, a.status)
            and (
                not q
                or q.lower() in a.display_name.lower()
                or a.user_id.startswith(q.lower())
            )
        ]
        page = found[offset:] if limit is None else found[offset : offset + limit]
        return page, len(found)

    def create(
        self,
        user_id: str,
        display_name: str,
        *,
        status: AccountStatus = AccountStatus.PENDING,
        role: AccountRole = AccountRole.USER,
        audit_source: str | None = None,
    ) -> Account:
        """Create an account; refuse a duplicate."""
        if user_id in self.accounts:
            raise AccountExistsError(user_id)
        account = make_account(
            user_id, status=status, role=role, display_name=display_name
        )
        self.accounts[user_id] = account
        self.audit_sources.append(audit_source)
        return account

    def create_on_first_login(
        self,
        user_id: str,
        display_name: str,
        *,
        status: AccountStatus = AccountStatus.PENDING,
        max_accounts: int | None = None,
    ) -> Account:
        """Create the account once (cap checked like the real repository)."""
        if user_id not in self.accounts:
            if max_accounts is not None and self.occupied() >= max_accounts:
                raise RegistrationFullError(user_id)
            self.accounts[user_id] = make_account(
                user_id, status=status, display_name=display_name
            )
            self.audit_sources.append("first_login")
        return self.accounts[user_id]

    def occupied(self) -> int:
        """Count the accounts holding a place (every status but rejected)."""
        return sum(
            a.status is not AccountStatus.REJECTED for a in self.accounts.values()
        )

    def _update(self, user_id: str, **changes) -> Account | None:
        if user_id not in self.accounts:
            return None
        self.accounts[user_id] = replace(self.accounts[user_id], **changes)
        return self.accounts[user_id]

    def set_role(
        self, user_id: str, role: AccountRole, *, audit_source: str | None = None
    ) -> Account | None:
        """Change the role."""
        self.audit_sources.append(audit_source)
        return self._update(user_id, role=role)

    def change_status(
        self, user_id: str, action: AccountAction, *, actor_id: str
    ) -> Account:
        """Apply the real transition rules and journal the change."""
        account = self.accounts.get(user_id)
        if account is None:
            raise AccountNotFoundError(user_id)
        target = next_status(
            action,
            account.status,
            role=account.role,
            user_id=user_id,
            actor_id=actor_id,
        )
        updated = self._update(
            user_id,
            status=target,
            status_changed_at=datetime.now(UTC),
            status_changed_by=actor_id,
        )
        self.journal.add(
            actor_id=actor_id,
            action=f"account.{action}",
            target=user_id,
            details={"from": str(account.status), "to": str(target)},
        )
        return updated

    def update_display_name(self, user_id: str, display_name: str) -> Account | None:
        """Change the display name."""
        return self._update(user_id, display_name=display_name)

    def complete_onboarding(self, user_id: str) -> Account | None:
        """Record the first completion date only."""
        account = self.accounts.get(user_id)
        if account is None or account.onboarding_completed_at is not None:
            return account
        return self._update(user_id, onboarding_completed_at=datetime.now(UTC))

    def touch_last_seen(self, user_id: str) -> None:
        """Record the call."""
        self.touched.append(user_id)

    def _approved_admins(self) -> list[str]:
        return [
            a.user_id
            for a in self.accounts.values()
            if a.role is AccountRole.ADMIN and a.status is AccountStatus.APPROVED
        ]

    def is_admin(self, user_id: str) -> bool:
        """Tell whether ``user_id`` has an account with the administrator role."""
        account = self.accounts.get(user_id)
        return account is not None and account.role == AccountRole.ADMIN

    def is_last_admin(self, user_id: str) -> bool:
        """Tell whether ``user_id`` is the only approved administrator."""
        return self._approved_admins() == [user_id]

    def delete(self, user_id: str, *, actor_id: str, health_rows: int = 0) -> bool:
        """Delete the account and journal it, like the real repository."""
        if self._approved_admins() == [user_id]:
            raise LastAdminError(user_id)
        deleted = self.accounts.pop(user_id, None) is not None
        self.calls.append("account")
        self.journal.add(
            actor_id=actor_id,
            action="account.delete",
            target=user_id,
            details={
                "by": "self" if actor_id == user_id else "admin",
                "account": deleted,
                "health_rows": health_rows,
            },
        )
        return deleted


class FakeHealthData:
    """Stands in for cardiolab's ``delete_user_data``: rows per user."""

    def __init__(self, calls: list[str], **rows: int) -> None:
        """Start with ``rows[user_id]`` health rows per user."""
        self.rows = dict(rows)
        self.calls = calls

    def __call__(self, user_id: str) -> dict[str, int]:
        """Erase the user's rows and return the count (idempotent)."""
        self.calls.append("health")
        return {"hrv_features": self.rows.pop(user_id, 0), "user_profiles": 0}


class FakeAuthAdmin:
    """Stands in for Keycloak's admin API: users kept in a dict.

    ``fail`` makes every call raise ``AuthAdminError`` (Keycloak down);
    ``configured=False`` behaves like a missing client secret.
    """

    def __init__(
        self, calls: list[str] | None = None, *users: str, configured: bool = True
    ) -> None:
        """Start with the given users, enabled and with a verified email."""
        self.users = {
            u: IdentityUser(u, enabled=True, email_verified=True) for u in users
        }
        self.calls = calls if calls is not None else []
        self.configured = configured
        self.fail = False
        self.logged_out: list[str] = []
        self.lookups: list[str] = []

    def add(
        self,
        user_id: str,
        *,
        enabled: bool = True,
        email_verified: bool = True,
        first_name: str | None = "Test",
        email: str | None = None,
    ) -> None:
        """Add a Keycloak user."""
        self.users[user_id] = IdentityUser(
            user_id, enabled, email_verified, first_name, email
        )

    def ensure_configured(self) -> None:
        """Refuse when not configured, like a missing client secret."""
        if not self.configured:
            raise AuthAdminUnavailableError("not configured")

    def _check(self) -> None:
        self.ensure_configured()
        if self.fail:
            raise AuthAdminError("Keycloak answered 500")

    def get_user(self, user_id: str) -> IdentityUser | None:
        """Return the user, or ``None``."""
        self.lookups.append(user_id)
        self._check()
        return self.users.get(user_id)

    def delete_user(self, user_id: str) -> bool:
        """Delete the user, or fail when ``self.fail`` is set."""
        self.calls.append("auth")
        self._check()
        return self.users.pop(user_id, None) is not None

    def logout(self, user_id: str) -> None:
        """Record that the user's sessions were ended."""
        self._check()
        self.logged_out.append(user_id)


class FakeMailer:
    """Same interface as ``SmtpMailer``: e-mails kept in ``sent``.

    ``configured=False`` behaves like a missing ``SMTP_HOST``; ``fail`` makes
    ``send`` raise like an SMTP server refusing the message.
    """

    def __init__(self, *, configured: bool = True) -> None:
        """Start without any e-mail."""
        self.sent: list[Email] = []
        self.configured = configured
        self.fail = False

    def ensure_configured(self) -> None:
        """Refuse when not configured."""
        if not self.configured:
            raise MailerUnavailableError("not configured")

    def send(self, email: Email) -> None:
        """Keep the e-mail, or fail when ``self.fail`` is set."""
        self.ensure_configured()
        if self.fail:
            raise smtplib.SMTPRecipientsRefused({email.to: (550, b"refused")})
        self.sent.append(email)


class FakeSettingsRepository:
    """Same interface as ``SettingsRepository``, backed by a dict."""

    def __init__(self, **values: object) -> None:
        """Start with the given settings."""
        self.values = dict(values)

    def get(self, key: str) -> object | None:
        """Return the value of ``key``, or ``None``."""
        return self.values.get(key)


class FakeRegistrationRepository:
    """Same interface as ``RegistrationRepository``.

    Places are counted in ``accounts`` (a ``FakeAccountRepository``); changes
    are journaled in ``journal`` like the real repository.
    """

    def __init__(
        self,
        settings: RegistrationSettings | None = None,
        *,
        accounts: FakeAccountRepository | None = None,
        journal: FakeAuditRepository | None = None,
    ) -> None:
        """Start with ``settings`` (closed by default)."""
        self.settings = settings or RegistrationSettings()
        self.accounts = accounts or FakeAccountRepository()
        self.journal = journal or FakeAuditRepository()
        self.updated_at: datetime | None = None
        self.updated_by: str | None = None

    def stored(self) -> StoredRegistration:
        """Return the setting and its last change."""
        return StoredRegistration(self.settings, self.updated_at, self.updated_by)

    def get(self) -> RegistrationSettings:
        """Return the setting."""
        return self.settings

    def occupied(self) -> int:
        """Count the places taken in ``accounts``."""
        return self.accounts.occupied()

    def update(
        self, settings: RegistrationSettings, *, actor_id: str
    ) -> StoredRegistration:
        """Replace and journal; the same value changes nothing."""
        if settings != self.settings:
            self.journal.add(
                actor_id=actor_id,
                action="registration.update",
                target=None,
                details={"from": self.settings.to_value(), "to": settings.to_value()},
            )
            self.settings = settings
            self.updated_at = datetime.now(UTC)
            self.updated_by = actor_id
        return self.stored()


class FakeConsentRepository:
    """Same interface as ``ConsentRepository``: rows kept per user, newest first.

    Changes go through the real rules (``decide``).
    """

    def __init__(self) -> None:
        """Start without any row."""
        self.rows: dict[str, list[ConsentRecord]] = {}

    def history(self, user_id: str) -> list[ConsentRecord]:
        """Return the user's rows, newest first."""
        return list(self.rows.get(user_id, []))

    def record(
        self,
        user_id: str,
        consent_type: ConsentType,
        *,
        granted: bool,
        version: str,
        current_version: str,
    ) -> bool:
        """Apply the real rules; add a row when something changes."""
        rows = self.rows.setdefault(user_id, [])
        last = next((r for r in rows if r.consent_type == consent_type), None)
        source = decide(
            consent_type,
            granted=granted,
            version=version,
            current_version=current_version,
            last=last,
        )
        if source is None:
            return False
        rows.insert(
            0,
            ConsentRecord(consent_type, version, granted, source, datetime.now(UTC)),
        )
        return True


class FakeBetaSurveyRepository:
    """Same interface as ``BetaSurveyRepository``, backed by a dict.

    ``accounts`` (optional) is checked by ``save``, like the foreign key.
    """

    def __init__(self, accounts: "FakeAccountRepository | None" = None) -> None:
        """Start without any answer."""
        self.responses: dict[str, SurveyResponse] = {}
        self._accounts = accounts

    def get(self, user_id: str) -> SurveyResponse | None:
        """Return the user's answers, or ``None``."""
        return self.responses.get(user_id)

    def save(self, user_id: str, version: str, answers: dict) -> SurveyResponse:
        """Create or replace; a replacement keeps ``submitted_at``."""
        if self._accounts is not None and self._accounts.get(user_id) is None:
            raise AccountNotFoundError(user_id)
        now = datetime.now(UTC)
        previous = self.responses.get(user_id)
        self.responses[user_id] = SurveyResponse(
            version=version,
            answers=dict(answers),
            submitted_at=previous.submitted_at if previous else now,
            updated_at=now if previous else None,
        )
        return self.responses[user_id]

    def delete(self, user_id: str) -> bool:
        """Delete the user's answers; tell whether there were any."""
        return self.responses.pop(user_id, None) is not None


def make_feature(
    key: str,
    state: FeatureState = FeatureState.OFF,
    *,
    locked: bool = False,
    label: str = "Test",
) -> Feature:
    """Build a feature as the database would return it."""
    return Feature(
        key=key,
        label=label,
        state=state,
        requires=None,
        locked=locked,
        updated_at=datetime(2026, 12, 14, tzinfo=UTC),
    )


class FakeFeatureRepository:
    """Same interface as ``FeatureRepository``, backed by dicts.

    Overrides need an account in ``accounts`` (a ``FakeAccountRepository``);
    changes are journaled in ``journal`` like the real repository.
    """

    def __init__(
        self,
        *features: Feature,
        accounts: FakeAccountRepository | None = None,
        journal: FakeAuditRepository | None = None,
    ) -> None:
        """Start with the given features and no override."""
        self.features = {f.key: f for f in features}
        self.overrides: dict[tuple[str, str], bool] = {}
        self.accounts = accounts or FakeAccountRepository()
        self.journal = journal or FakeAuditRepository()

    def get(self, key: str) -> Feature | None:
        """Return the feature, or ``None``."""
        return self.features.get(key)

    def list_features(self) -> list[Feature]:
        """Return every feature, by key."""
        return [self.features[k] for k in sorted(self.features)]

    def list_overrides(self) -> list[FeatureOverride]:
        """Return every override, by feature then user."""
        return [
            FeatureOverride(user, key, enabled)
            for (user, key), enabled in sorted(
                self.overrides.items(), key=lambda item: (item[0][1], item[0][0])
            )
        ]

    def overrides_for(self, user_id: str) -> dict[str, bool]:
        """Return the user's overrides, by feature key."""
        return {k: e for (u, k), e in self.overrides.items() if u == user_id}

    def access(self, key: str, user_id: str) -> tuple[Feature | None, bool | None]:
        """Return the feature and the user's override."""
        feature = self.features.get(key)
        if feature is None:
            return None, None
        return feature, self.overrides.get((user_id, key))

    def set_state(self, key: str, state: FeatureState, *, actor_id: str) -> Feature:
        """Change the state like the real repository."""
        feature = self.features.get(key)
        if feature is None:
            raise FeatureNotFoundError(key)
        if feature.locked and state is not FeatureState.ALL:
            raise FeatureLockedError(key)
        if feature.state is not state:
            self.features[key] = replace(feature, state=state)
            self.journal.add(
                actor_id=actor_id,
                action="feature.update",
                target=key,
                details={"from": str(feature.state), "to": str(state)},
            )
        return self.features[key]

    def set_override(
        self, key: str, user_id: str, *, enabled: bool, actor_id: str
    ) -> FeatureOverride:
        """Create or replace an override like the real repository."""
        feature = self.features.get(key)
        if feature is None:
            raise FeatureNotFoundError(key)
        if feature.locked:
            raise FeatureLockedError(key)
        if self.accounts.get(user_id) is None:
            raise AccountNotFoundError(user_id)
        self.overrides[(user_id, key)] = enabled
        self.journal.add(
            actor_id=actor_id,
            action="feature.override.set",
            target=user_id,
            details={"feature": key, "enabled": enabled},
        )
        return FeatureOverride(user_id, key, enabled)

    def delete_override(self, key: str, user_id: str, *, actor_id: str) -> bool:
        """Remove an override; journal only an actual removal."""
        deleted = self.overrides.pop((user_id, key), None) is not None
        if deleted:
            self.journal.add(
                actor_id=actor_id,
                action="feature.override.delete",
                target=user_id,
                details={"feature": key},
            )
        return deleted


class FakeWaitlistRepository:
    """Same interface as ``WaitlistRepository``, backed by a dict.

    ``max_entries`` caps the list like ``WAITLIST_MAX_ENTRIES``; changes are
    journaled in ``journal`` like the real repository (counts only).
    """

    def __init__(
        self, *, max_entries: int = 10_000, journal: FakeAuditRepository | None = None
    ) -> None:
        """Start with an empty list."""
        self.rows: dict[str, WaitlistEntry] = {}
        self.max_entries = max_entries
        self.journal = journal or FakeAuditRepository()

    def add(self, email: str) -> bool:
        """Add, or renew the consent of a listed address; ``False`` when full."""
        known = self.rows.get(email)
        if known is None and len(self.rows) >= self.max_entries:
            return False
        self.rows[email] = WaitlistEntry(
            email, datetime.now(UTC), known.notified_at if known else None
        )
        return True

    def entries(self) -> list[WaitlistEntry]:
        """Return the addresses, oldest first."""
        return sorted(self.rows.values(), key=lambda e: (e.consent_at, e.email))

    def claim(self, *, actor_id: str) -> list[str]:
        """Mark the addresses not being notified; journal the count."""
        emails = sorted(e.email for e in self.rows.values() if e.notified_at is None)
        for email in emails:
            self.rows[email] = replace(self.rows[email], notified_at=datetime.now(UTC))
        if emails:
            self.journal.add(
                actor_id=actor_id,
                action="waitlist.notify",
                target=None,
                details={"queued": len(emails)},
            )
        return emails

    def remove(self, email: str) -> None:
        """Delete an address whose e-mail has left."""
        self.rows.pop(email, None)

    def release(self, email: str) -> None:
        """Give back an address whose e-mail failed."""
        if email in self.rows:
            self.rows[email] = replace(self.rows[email], notified_at=None)

    def delete(self, email: str, *, actor_id: str) -> bool:
        """Delete on request, journaled without the address."""
        if self.rows.pop(email, None) is None:
            return False
        self.journal.add(
            actor_id=actor_id, action="waitlist.delete", target=None, details={}
        )
        return True

    @contextmanager
    def opened(self) -> Iterator["FakeWaitlistRepository"]:
        """Stand-in for the connection opened after the response."""
        yield self


class FakeHRVRepository:
    """The part of cardiolab's ``HRVRepository`` the API uses, in memory.

    ``get_repository`` can be replaced by ``lambda: fake``: the same store is
    reopened by every ``with``.
    """

    def __init__(self) -> None:
        """Start without any profile, training session or measurement."""
        self.profiles: dict[str, dict] = {}
        self.sessions: dict[str, list[dict]] = {}
        self.features: dict[tuple[str, str], HRVFeatures] = {}
        self.orthostatic: dict[tuple[str, str], OrthostaticRecord] = {}
        self.raw: dict[tuple[str, str, str], dict] = {}

    def __enter__(self) -> "FakeHRVRepository":
        """Support ``with get_repository() as repo``."""
        self._saved = deepcopy((self.profiles, self.sessions))
        return self

    def __exit__(self, exc_type: object, *exc_info: object) -> bool:
        """Roll the profiles and sessions back on an exception, like cardiolab."""
        if exc_type is not None:
            self.profiles, self.sessions = self._saved
        return False

    def load_user_profile(self, user_id: str) -> dict | None:
        """Return a copy of the stored row, or ``None``."""
        row = self.profiles.get(user_id)
        return dict(row) if row else None

    def load_training_sessions(self, user_id: str) -> list[dict]:
        """Return the user's sessions."""
        return list(self.sessions.get(user_id, []))

    def save_user_profile(self, user_id: str, **fields: object) -> None:
        """Replace the stored row."""
        self.profiles[user_id] = {"user_id": user_id, **fields}

    def load_training_session(self, user_id: str, activity_id: str) -> dict | None:
        """Return a copy of a session of ``user_id``, or ``None``."""
        for session in self.sessions.get(user_id, []):
            if session["activity_id"] == activity_id:
                return dict(session)
        return None

    def save_training_session(self, user_id: str, date: str, **fields: object) -> str:
        """Add a session, with every column cardiolab returns."""
        activity_id = str(uuid.uuid4())
        row = dict.fromkeys(
            (
                "duration_min",
                "sport_type",
                "trimp",
                "notes",
                "rpe",
                "hr_mean",
                "hr_peak",
                "hr_peak_optical",
                "source",
                "start_time",
            )
        )
        self.sessions.setdefault(user_id, []).append(
            {
                "activity_id": activity_id,
                "date": date,
                **row,
                "created_at": datetime.now(UTC),
                **fields,
            }
        )
        return activity_id

    def update_training_loads(
        self, user_id: str, loads: dict[str, float | None]
    ) -> int:
        """Replace the load of several sessions of ``user_id``."""
        found = [s for s in self.sessions.get(user_id, []) if s["activity_id"] in loads]
        for session in found:
            session["trimp"] = loads[session["activity_id"]]
        return len(found)

    def delete_training_session(self, user_id: str, activity_id: str) -> bool:
        """Remove a session of ``user_id``."""
        before = self.sessions.get(user_id, [])
        kept = [s for s in before if s["activity_id"] != activity_id]
        self.sessions[user_id] = kept
        return len(kept) < len(before)

    def load_readiness_scores(
        self, user_id: str, protocol: str
    ) -> dict[str, float | None]:
        """Return the stored score of each measured day."""
        if protocol == "orthostatic":
            return {
                day: test.readiness_score
                for (user, day), test in self.orthostatic.items()
                if user == user_id
            }
        return {
            day: item.score
            for (user, day), item in self.features.items()
            if user == user_id
        }

    def update_training_session(
        self, user_id: str, activity_id: str, **fields: object
    ) -> bool:
        """Change fields of a session of ``user_id``, like cardiolab."""
        if not user_id:
            raise ValueError("user_id is required")
        for session in self.sessions.get(user_id, []):
            if session["activity_id"] == activity_id:
                session.update(fields)
                return True
        return False

    def save_raw_session(
        self, rr, user_id: str, date: str, protocol: str, **fields: object
    ) -> None:
        """Replace the RR intervals of a day."""
        self.raw[(user_id, date, protocol)] = {
            "date": date,
            "rr": list(rr.intervals),
            **fields,
        }

    def load_raw_session(self, user_id: str, date: str, protocol: str):
        """Return the RR intervals of a day, or ``None``."""
        row = self.raw.get((user_id, date, protocol))
        return row and RRSeries(row["rr"])

    def list_raw_sessions(self, user_id: str, protocol: str) -> list[dict]:
        """Return the stored recordings of a protocol, oldest first."""
        return [
            row
            for (user, _, proto), row in sorted(self.raw.items())
            if (user, proto) == (user_id, protocol)
        ]

    def save_features(self, features, user_id: str) -> None:
        """Replace the results of one or several days."""
        for item in features if isinstance(features, list) else [features]:
            self.features[(user_id, item.date)] = replace(item)

    def load_features(self, user_id: str) -> list[HRVFeatures]:
        """Return copies of the results, oldest first."""
        return [
            replace(item)
            for (user, _), item in sorted(self.features.items())
            if user == user_id
        ]

    def load_features_for_date(self, user_id: str, date: str) -> HRVFeatures | None:
        """Return a copy of the results of a day, or ``None``."""
        item = self.features.get((user_id, date))
        return replace(item) if item else None

    def save_orthostatic(self, result, user_id: str, date: str) -> None:
        """Replace the test of a day; its RR intervals are not kept in it."""
        supine, transition, standing = (
            result.phases.supine,
            result.phases.transition,
            result.phases.standing,
        )
        self.orthostatic[(user_id, date)] = OrthostaticRecord(
            date=date,
            supine=replace(supine.features, date=date, duration=supine.duration_sec),
            standing=replace(
                standing.features, date=date, duration=standing.duration_sec
            ),
            transition_features=transition.features,
            transition_start_sec=transition.start_sec,
            transition_end_sec=transition.end_sec,
            transition_duration_sec=transition.duration_sec,
            transition_delta_hr=transition.delta_hr,
            transition_peak_hr=transition.peak_hr,
            hr_response=result.hr_response,
            lf_hf_ratio_change=result.lf_hf_ratio_change,
            hf_response_pct=result.hf_response_pct,
            hf_hr_pct_change=result.hf_hr_pct_change,
            lf_hr_pct_change=result.lf_hr_pct_change,
            delta_rmssd=result.delta_rmssd,
            interpretation=result.interpretation,
            score=result.score,
            quality=result.quality,
            readiness_score=result.readiness_score,
        )

    def load_orthostatic(self, user_id: str) -> list[OrthostaticRecord]:
        """Return copies of the tests, oldest first."""
        return [
            replace(item)
            for (user, _), item in sorted(self.orthostatic.items())
            if user == user_id
        ]

    def load_orthostatic_for_date(
        self, user_id: str, date: str
    ) -> OrthostaticRecord | None:
        """Return a copy of the test of a day, or ``None``."""
        item = self.orthostatic.get((user_id, date))
        return replace(item) if item else None

    def update_orthostatic_readiness(self, user_id: str, scores: dict) -> int:
        """Change only the readiness of the given days."""
        for day, score in scores.items():
            self.orthostatic[(user_id, day)].readiness_score = score
        return len(scores)

    def delete_measurement(self, user_id: str, protocol: str, date: str) -> bool:
        """Delete the results and the RR intervals of a day."""
        results = self.orthostatic if protocol == "orthostatic" else self.features
        found = results.pop((user_id, date), None)
        raw = self.raw.pop((user_id, date, protocol), None)
        return found is not None or raw is not None
