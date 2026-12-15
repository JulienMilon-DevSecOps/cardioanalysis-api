"""Content of the e-mails sent by the API, in French (Figma prompt 16 ter).

Each function returns the subject, a plain text part and an HTML part. Values
coming from users (display names) are escaped in the HTML part. A link is
only added when the site address (``APP_URL``) is known.

The HTML is deliberately simple (one column, inline styles): it is read in
webmails and mobile apps that ignore style sheets.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

_SIGNATURE = "L'équipe cardioanalysis"


@dataclass(frozen=True)
class MailContent:
    """Subject and body of an e-mail, before the recipient is known."""

    subject: str
    text: str
    html: str


def _html(title: str, paragraphs: list[str], button: tuple[str, str] | None) -> str:
    """Wrap escaped paragraphs (already HTML) and an optional button."""
    body = "".join(
        f'<p style="margin:0 0 16px;line-height:1.5">{p}</p>' for p in paragraphs
    )
    if button:
        label, url = button
        body += (
            '<p style="margin:24px 0"><a href="'
            + escape(url, quote=True)
            + '" style="background:#e11d48;color:#ffffff;padding:12px 20px;'
            'border-radius:8px;text-decoration:none;display:inline-block">'
            + escape(label)
            + "</a></p>"
        )
    return (
        '<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">'
        f"<title>{escape(title)}</title></head>"
        '<body style="margin:0;padding:24px;background:#f5f5f4;'
        'font-family:Arial,Helvetica,sans-serif;color:#1c1917">'
        '<div style="max-width:560px;margin:0 auto;background:#ffffff;'
        'border-radius:12px;padding:32px">'
        f"{body}"
        f'<p style="margin:24px 0 0;color:#78716c">{escape(_SIGNATURE)}</p>'
        "</div></body></html>"
    )


def _text(paragraphs: list[str], link: tuple[str, str] | None) -> str:
    lines = list(paragraphs)
    if link:
        lines.append(f"{link[0]} : {link[1]}")
    lines.append(_SIGNATURE)
    return "\n\n".join(lines) + "\n"


def account_approved(display_name: str, app_url: str = "") -> MailContent:
    """Tell the user their beta account is open."""
    subject = "Votre compte cardioanalysis est ouvert"
    first = f"Bonne nouvelle {display_name}, votre compte est ouvert."
    rest = (
        "À votre première connexion, quelques écrans vous aideront à choisir "
        "votre mesure du matin et votre méthode de charge (3 minutes)."
    )
    link = ("Me connecter", app_url) if app_url else None
    return MailContent(
        subject=subject,
        text=_text([first, rest], link),
        html=_html(
            subject,
            [
                f"Bonne nouvelle {escape(display_name)}, votre compte est ouvert.",
                escape(rest),
            ],
            link,
        ),
    )


def account_rejected(display_name: str) -> MailContent:
    """Tell the user their beta request was not accepted this time."""
    subject = "Votre demande d'accès à la bêta"
    paragraphs = [
        "Merci pour votre intérêt.",
        "Les places de cette phase de la bêta sont limitées et votre demande "
        "n'a pas été retenue cette fois. Nous vous préviendrons de la "
        "prochaine ouverture.",
        "Vous pouvez supprimer votre compte et toutes vos données à tout "
        "moment, depuis l'application.",
    ]
    greeting = f"Bonjour {display_name},"
    return MailContent(
        subject=subject,
        text=_text([greeting, *paragraphs], None),
        html=_html(
            subject,
            [f"Bonjour {escape(display_name)},", *map(escape, paragraphs)],
            None,
        ),
    )


def new_request(display_name: str, app_url: str = "") -> MailContent:
    """Tell the administrator a new account waits for approval."""
    # One line: a display name never breaks the Subject header
    subject = f"Nouvelle demande d'accès à la bêta : {' '.join(display_name.split())}"
    rest = "Validez-la ou refusez-la dans la page Administration."
    link = ("Ouvrir cardioanalysis", app_url) if app_url else None
    return MailContent(
        subject=subject,
        text=_text([f"{display_name} demande à rejoindre la bêta.", rest], link),
        html=_html(
            subject,
            [f"{escape(display_name)} demande à rejoindre la bêta.", escape(rest)],
            link,
        ),
    )


def account_opened_automatically(display_name: str, app_url: str = "") -> MailContent:
    """Tell the administrator an account was opened by automatic approval."""
    # One line: a display name never breaks the Subject header
    subject = f"Nouveau compte bêta ouvert : {' '.join(display_name.split())}"
    rest = (
        "La validation automatique est active : le compte est ouvert sans "
        "attendre votre accord. Vous pouvez le suspendre dans la page "
        "Administration."
    )
    link = ("Ouvrir cardioanalysis", app_url) if app_url else None
    return MailContent(
        subject=subject,
        text=_text([f"{display_name} a rejoint la bêta.", rest], link),
        html=_html(
            subject,
            [f"{escape(display_name)} a rejoint la bêta.", escape(rest)],
            link,
        ),
    )


def registration_reopened(app_url: str = "") -> MailContent:
    """Tell a waiting-list address that registration is open again."""
    subject = "Les inscriptions à la bêta cardioanalysis sont ouvertes"
    paragraphs = [
        "Bonjour,",
        "Vous nous aviez laissé votre adresse pour être prévenu : les "
        "inscriptions à la bêta de cardioanalysis sont de nouveau ouvertes.",
        "Votre adresse est maintenant effacée de notre liste d'attente : "
        "vous ne recevrez plus d'autre e-mail de notre part.",
    ]
    link = ("Rejoindre la bêta", app_url) if app_url else None
    return MailContent(
        subject=subject,
        text=_text(paragraphs, link),
        html=_html(subject, [escape(p) for p in paragraphs], link),
    )
