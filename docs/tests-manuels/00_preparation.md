# Préparation des tests manuels

Les tests manuels se font **en local**, jamais sur des données réelles. Chaque page crée des
**comptes jetables**, puis les efface à la fin avec toutes leurs données. Les e-mails restent
dans Mailpit (`http://localhost:8025`), quel que soit le fichier `.env`.

## Il faut

- Docker, `uv`, `curl` et `bash`.
- Votre propre stack locale : PostgreSQL, Keycloak et Mailpit (ci-dessous).
- Le fichier `.env` de l'API et les migrations appliquées sur la base locale
  (voir [Getting started](../../README.md#getting-started-local)).

### Votre stack locale

Le projet ne fournit pas de stack. Indiquez le dossier de votre fichier Docker Compose dans
le `.env` de l'API :

```bash
IDENTITY_DIR="../ma-stack-locale"     # relatif à la racine du projet, ou absolu
IDENTITY_ENV_FILE=".env"              # fichier de variables, dans ce dossier
```

Elle doit contenir :

| Service | Attendu |
|---|---|
| `postgres` | PostgreSQL 17, avec la base et le schéma `cardioanalysis` |
| `keycloak` | Keycloak 26, avec le realm `cardioanalysis` et ses clients |
| `mailpit` | SMTP sur le port 1025, page web sur le port 8025 |

Les noms `postgres` et `keycloak` sont obligatoires. En plus des clients décrits dans
[Getting started](../../README.md#getting-started-local), le realm a un client public
`cardioanalysis-dev`, avec « Direct access grants » activé. Il est réservé aux tests locaux.

Le fichier de variables de la stack doit définir :

| Variable | Contenu |
|---|---|
| `POSTGRES_USER` | Superutilisateur de PostgreSQL |
| `CARDIOANALYSIS_DB_NAME` | Nom de la base de l'API |
| `KC_HOSTNAME` | Adresse de Keycloak, par exemple `http://localhost:8080` |
| `KC_BOOTSTRAP_ADMIN_USERNAME`, `KC_BOOTSTRAP_ADMIN_PASSWORD` | Administrateur de Keycloak |
| `KC_ADMIN_CLIENT_SECRET` | Secret du client `cardioanalysis-admin`, pour `pytest -m keycloak` |
| `KC_DEV_CLIENT_ENABLED` | `true`, pour `pytest -m keycloak` |

## Déroulement

Tout se lance **dans le même terminal**, depuis la racine du projet :

1. Coller le bloc « Démarrer » de la page.
2. Coller les blocs de test dans l'ordre. Le résultat attendu est écrit à droite.
3. Coller le bloc « Nettoyer et arrêter », **même si un test a échoué**.

## Fonctions

Elles sont dans [fonctions.sh](fonctions.sh).

| Fonction | Rôle |
|---|---|
| `stack_start`, `stack_stop` | Démarrer et arrêter PostgreSQL, Keycloak et Mailpit |
| `api_start`, `api_stop` | Démarrer et arrêter l'API sur le port 8001 |
| `compte_creer`, `compte_supprimer` | Créer et effacer le compte de test, approuvé |
| `identite_creer` | Créer un utilisateur Keycloak sans compte |
| `admin_creer`, `admin_supprimer` | Créer et effacer l'administrateur de test |
| `jeton` | Renouveler le jeton, qui dure 5 minutes |
| `appel …`, `appel_admin …` | Appeler l'API avec le jeton du compte ou de l'administrateur : réponse, puis statut HTTP |
| `fonctionnalite <clé> true\|false` | Ouvrir ou fermer une fonctionnalité pour ce compte |
| `accord <type>` | Donner un accord, par exemple `health_data` |
| `accords_obligatoires` | Donner les trois accords obligatoires |
| `mails`, `mails_vider` | Lister et effacer les e-mails reçus |
| `reglage_garder <clé>`, `reglage_remettre <clé>` | Garder un réglage, puis le remettre |
| `sql "…"` | Lire la base locale |

## En cas de problème

| Symptôme | Solution |
|---|---|
| `IDENTITY_DIR absent ou incorrect` | Corriger `IDENTITY_DIR` dans le `.env` de l'API, puis recharger les fonctions |
| Réponse `401` | Le jeton a expiré : `jeton` |
| `Jeton : 0 caractères` | Keycloak n'est pas démarré, ou le client `cardioanalysis-dev` est désactivé |
| L'API ne démarre pas | Lire le fichier indiqué par `echo $JOURNAL_API` |
