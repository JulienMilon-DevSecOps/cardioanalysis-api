"""Application configuration.

Loads environment variables from .env and exposes them as settings.
"""

import os
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from dotenv import load_dotenv

# Fichier d'env à charger — toujours résolu depuis la racine du projet (pas le
# répertoire courant du process, qui dépend d'où `uvicorn` est lancé).
# Permet de faire tourner l'app en local tout en pointant sur un autre
# environnement (ex. celui du NAS) : `ENV_FILE=.env.nas uvicorn app.main:app --reload`.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_env_path = Path(os.getenv("ENV_FILE", ".env"))
if not _env_path.is_absolute():
    _env_path = _PROJECT_ROOT / _env_path

load_dotenv(_env_path)

try:
    APP_VERSION: str = version("cardioanalysis-api")
except PackageNotFoundError:
    APP_VERSION = "0.1.0"

# Keycloak — vérification des jetons RS256 (voir app/auth/dependency.py).
# Issuer = URL du realm, exactement comme dans le claim « iss » des jetons ;
# les clés publiques sont lues sur {issuer}/protocol/openid-connect/certs.
KEYCLOAK_ISSUER: str = os.getenv("KEYCLOAK_ISSUER", "").rstrip("/")
KEYCLOAK_AUDIENCE: str = os.getenv("KEYCLOAK_AUDIENCE", "cardioanalysis-api")


def _flag(name: str) -> bool:
    """Read a true/false variable: ``true``, ``1`` or ``yes`` mean true."""
    return os.getenv(name, "").strip().lower() in {"true", "1", "yes"}


# L'issuer doit être en https, sauf sur la machine locale (app/auth/issuer.py).
# true : http accepté quand même, avec un avertissement à chaque démarrage —
# réseau privé sans HTTPS seulement, jamais en recette ni en production.
KEYCLOAK_ALLOW_INSECURE_HTTP: bool = _flag("KEYCLOAK_ALLOW_INSECURE_HTTP")

# Keycloak — API d'administration (app/services/keycloak_admin.py) : compte de
# service du client ci-dessous, limité au droit manage-users (lire, supprimer,
# déconnecter un utilisateur). Le secret n'est jamais journalisé ni renvoyé.
KEYCLOAK_ADMIN_CLIENT_ID: str = os.getenv(
    "KEYCLOAK_ADMIN_CLIENT_ID", "cardioanalysis-admin"
)
KEYCLOAK_ADMIN_CLIENT_SECRET: str = os.getenv("KEYCLOAK_ADMIN_CLIENT_SECRET", "")

# E-mails envoyés par l'API (voir app/services/mailer.py) : compte ouvert,
# demande refusée, nouvelle demande (administrateur), liste d'attente.
# SMTP_HOST vide → aucun e-mail n'est envoyé (développement, tests).
# SMTP_SECURITY : ssl (port 465), starttls (port 587) ou none (Mailpit local,
# sans mot de passe : un mot de passe sur une connexion en clair est refusé).
SMTP_HOST: str = os.getenv("SMTP_HOST", "")
SMTP_PORT: int = int(os.getenv("SMTP_PORT", "465"))
SMTP_SECURITY: str = os.getenv("SMTP_SECURITY", "ssl").lower()
SMTP_USER: str = os.getenv("SMTP_USER", "")
SMTP_PASSWORD: str = os.getenv("SMTP_PASSWORD", "")
# Expéditeur (adresse du compte SMTP) et nom affiché
SMTP_SENDER: str = os.getenv("SMTP_SENDER", "")
SMTP_SENDER_NAME: str = os.getenv("SMTP_SENDER_NAME", "cardioanalysis")
# Adresse de réponse (les réponses ne vont pas dans la boîte d'envoi)
MAIL_REPLY_TO: str = os.getenv("MAIL_REPLY_TO", "")
# Destinataire des notifications « nouvelle demande » (vide → aucune)
MAIL_ADMIN_TO: str = os.getenv("MAIL_ADMIN_TO", "")
# Adresse publique du site, pour les liens des e-mails (vide → pas de lien)
APP_URL: str = os.getenv("APP_URL", "").rstrip("/")

# Sites web autorisés à appeler l'API depuis un navigateur (app/cors.py) :
# adresses séparées par des virgules, sans « / » final. Vide → aucun.
CORS_ALLOWED_ORIGINS: str = os.getenv("CORS_ALLOWED_ORIGINS", "")

# Noms d'hôte acceptés dans l'en-tête Host (app/http_guard.py), séparés par
# des virgules ; « *.exemple.fr » accepte les sous-domaines. Vide → aucun
# contrôle (poste local) : à fixer à chaque déploiement. /health est exempté.
ALLOWED_HOSTS: str = os.getenv("ALLOWED_HOSTS", "")

# Documentation de l'API (/docs, /redoc, /openapi.json). false par défaut :
# rien n'est publié tant qu'on ne le demande pas (true sur le poste local).
API_DOCS_ENABLED: bool = _flag("API_DOCS_ENABLED")

# Import de fichiers (app/uploads.py) : taille maximale d'un fichier, en Mo
IMPORT_MAX_SIZE_MB: int = int(os.getenv("IMPORT_MAX_SIZE_MB", "10"))

# Routes publiques (/v1/public/*) : appels par minute et par adresse
PUBLIC_RATE_LIMIT_PER_MINUTE: int = int(os.getenv("PUBLIC_RATE_LIMIT_PER_MINUTE", "30"))

# Liste d'attente (app/services/waitlist.py) : durée de conservation d'une
# adresse jamais prévenue (minimisation RGPD), et taille maximale de la liste
WAITLIST_RETENTION_DAYS: int = int(os.getenv("WAITLIST_RETENTION_DAYS", "365"))
WAITLIST_MAX_ENTRIES: int = int(os.getenv("WAITLIST_MAX_ENTRIES", "10000"))

# PostgreSQL — connexion applicative (voir app/services/db.py).
DB_HOST: str = os.getenv("DB_HOST", "")
DB_PORT: int = int(os.getenv("DB_PORT", "5432"))
DB_NAME: str = os.getenv("DB_NAME", "")
DB_USER: str = os.getenv("DB_USER", "")
DB_PASSWORD: str = os.getenv("DB_PASSWORD", "")
# Schéma applicatif : tables de l'API et suivi de ses migrations (app/migrate.py).
DB_SCHEMA: str = os.getenv("DB_SCHEMA", "cardioanalysis")
