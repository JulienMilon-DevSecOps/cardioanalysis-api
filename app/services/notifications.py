"""E-mails sent after an action: who receives what, and what to do on failure.

Called after the response (FastAPI ``BackgroundTasks``): sending never delays
nor cancels the action. A failure is logged, the action stays done.

The user's address is read from Keycloak when the e-mail is sent: the API
never stores it. The only stored addresses are those of the waiting list,
deleted once told (``app/services/waitlist.py``). Logs carry the kind of e-mail and the error type only: no
address, no user id, no server message (it may quote the address).
"""

from __future__ import annotations

import logging

from app.config import APP_URL, MAIL_ADMIN_TO
from app.services import mail_templates
from app.services.keycloak_admin import AuthAdmin
from app.services.mail_templates import MailContent
from app.services.mailer import Email, Mailer, MailerUnavailableError

logger = logging.getLogger(__name__)


def _send(mailer: Mailer, to: str, content: MailContent, kind: str) -> bool:
    """Send one e-mail; tell whether it left. Never raises."""
    try:
        mailer.send(
            Email(to=to, subject=content.subject, text=content.text, html=content.html)
        )
    except MailerUnavailableError:
        logger.info("E-mail %s not sent: mailer not configured", kind)
        return False
    except Exception as exc:  # noqa: BLE001 — a failed e-mail never breaks the API
        logger.error("E-mail %s not sent: %s", kind, type(exc).__name__)
        return False
    return True


def _send_to_user(
    user_id: str,
    content: MailContent,
    kind: str,
    *,
    mailer: Mailer,
    auth_admin: AuthAdmin,
) -> bool:
    """Look up the user's address in Keycloak, then send. Never raises."""
    try:
        mailer.ensure_configured()
    except MailerUnavailableError:
        logger.info("E-mail %s not sent: mailer not configured", kind)
        return False
    try:
        identity = auth_admin.get_user(user_id)
    except Exception as exc:  # noqa: BLE001 — Keycloak down: the action stays done
        logger.error(
            "E-mail %s not sent: address lookup failed (%s)", kind, type(exc).__name__
        )
        return False
    if identity is None or not identity.email:
        logger.warning("E-mail %s not sent: no address for the user", kind)
        return False
    return _send(mailer, identity.email, content, kind)


def account_approved(
    user_id: str, display_name: str, *, mailer: Mailer, auth_admin: AuthAdmin
) -> bool:
    """Send « Votre compte est ouvert »."""
    return _send_to_user(
        user_id,
        mail_templates.account_approved(display_name, APP_URL),
        "account_approved",
        mailer=mailer,
        auth_admin=auth_admin,
    )


def account_rejected(
    user_id: str, display_name: str, *, mailer: Mailer, auth_admin: AuthAdmin
) -> bool:
    """Send « Votre demande d'accès à la bêta » (not accepted)."""
    return _send_to_user(
        user_id,
        mail_templates.account_rejected(display_name),
        "account_rejected",
        mailer=mailer,
        auth_admin=auth_admin,
    )


def registration_reopened(email: str, *, mailer: Mailer) -> bool:
    """Tell a waiting-list address that registration is open again."""
    return _send(
        mailer,
        email,
        mail_templates.registration_reopened(APP_URL),
        "registration_reopened",
    )


def _send_to_admin(
    content: MailContent, kind: str, *, mailer: Mailer, admin_to: str | None
) -> bool:
    """Send to ``admin_to`` (default ``MAIL_ADMIN_TO``); nothing if it is empty."""
    recipient = admin_to if admin_to is not None else MAIL_ADMIN_TO
    if not recipient:
        return False
    return _send(mailer, recipient, content, kind)


def new_request(
    display_name: str, *, mailer: Mailer, admin_to: str | None = None
) -> bool:
    """Tell the administrator a new account waits for approval.

    ``admin_to`` defaults to ``MAIL_ADMIN_TO``; nothing is sent when it is empty.
    """
    return _send_to_admin(
        mail_templates.new_request(display_name, APP_URL),
        "new_request",
        mailer=mailer,
        admin_to=admin_to,
    )


def account_opened_automatically(
    display_name: str, *, mailer: Mailer, admin_to: str | None = None
) -> bool:
    """Tell the administrator an account was opened by automatic approval.

    ``admin_to`` defaults to ``MAIL_ADMIN_TO``; nothing is sent when it is empty.
    """
    return _send_to_admin(
        mail_templates.account_opened_automatically(display_name, APP_URL),
        "account_opened_automatically",
        mailer=mailer,
        admin_to=admin_to,
    )
