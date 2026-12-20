# 09 — Dépannage

## Appels à l'API

| Symptôme | Cause probable | Solution |
|---|---|---|
| 401 | Jeton expiré après 5 minutes, ou venant d'un autre realm | Demander un nouveau jeton |
| 403 `account_missing` | Utilisateur Keycloak supprimé ou désactivé | Vérifier l'utilisateur dans Keycloak |
| 403 `registration_closed` | Inscriptions fermées, par défaut sur une base neuve | Créer le compte avec `python -m app.accounts create`, ou ouvrir les inscriptions |
| 403 `email_not_verified` | Adresse non confirmée | La marquer vérifiée dans Keycloak |
| 403 `feature_disabled` | Fonctionnalité fermée pour ce compte | `GET /v1/admin/features` |
| 403 `consent_required` | Accord obligatoire manquant | Donner l'accord indiqué par `consent_type` |
| 503 `auth_unavailable` | Keycloak arrêté, ou `KEYCLOAK_ISSUER` vide | Démarrer Keycloak, vérifier `.env` |
| 503 `auth_admin_unavailable` | `KEYCLOAK_ADMIN_CLIENT_SECRET` absent ou faux | Vérifier `.env` |
| 503 `Database unavailable` | PostgreSQL arrêté, ou mauvais réglages `DB_*` | Démarrer PostgreSQL, vérifier `.env` |
| Navigateur : « blocked by CORS policy » | Site absent de `CORS_ALLOWED_ORIGINS` | Ajouter son adresse exacte, port compris, puis relancer l'API |

## Obtenir un jeton local

| Réponse de Keycloak | Cause | Solution |
|---|---|---|
| `invalid_client` | Client `cardioanalysis-dev` désactivé | L'activer dans le realm local |
| `Invalid user credentials` | Mauvais mot de passe | Réessayer ; plusieurs échecs bloquent le compte quelques minutes |
| `Account is not fully set up` | Action obligatoire en attente | Se connecter une fois à la page de compte de Keycloak |

## Outils

| Symptôme | Cause probable | Solution |
|---|---|---|
| L'API ne démarre pas | Réglage invalide | Lire le message d'erreur dans le terminal |
| `address already in use` | Une API tourne déjà sur le port 8001 | `ss -ltnp \| grep 8001`, puis l'arrêter |
| pytest : intégration « skipped » | `DB_HOST_TEST` absent | Compléter `.env` |
| pytest : `Connection refused` | PostgreSQL arrêté | Vérifier Docker et `IDENTITY_DIR` |
| `app.migrate` : « checksum mismatch » | Migration modifiée après avoir été appliquée | Annuler la modification, écrire une nouvelle migration |
| Pipeline : `uv.lock` « out of date » | Fichier non régénéré | `uv lock`, puis committer les deux fichiers |
