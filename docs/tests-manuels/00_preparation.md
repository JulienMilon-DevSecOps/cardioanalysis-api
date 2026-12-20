# Préparation des tests manuels

Les tests manuels se font **en local**, jamais sur des données réelles. Chaque page crée des
**comptes jetables**, puis les efface à la fin avec toutes leurs données. Les e-mails restent
dans Mailpit (`http://localhost:8025`), quel que soit le fichier `.env`.

## Il faut

- Docker, `uv`, `curl` et `bash`.
- Une stack PostgreSQL et Keycloak, dans le dossier indiqué par `IDENTITY_DIR`
  (voir [Getting started](../../README.md#getting-started-local)), avec le client Keycloak
  `cardioanalysis-dev` activé. La stack du mainteneur est dans un dépôt privé.
- Le fichier `.env` de l'API et les migrations appliquées sur la base locale.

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
| `mails`, `mails_vider` | Lister et effacer les e-mails reçus |
| `reglage_garder <clé>`, `reglage_remettre <clé>` | Garder un réglage, puis le remettre |
| `sql "…"` | Lire la base locale |

## En cas de problème

| Symptôme | Solution |
|---|---|
| Réponse `401` | Le jeton a expiré : `jeton` |
| `Jeton : 0 caractères` | Keycloak n'est pas démarré, ou le client `cardioanalysis-dev` est désactivé |
| L'API ne démarre pas | Lire le fichier indiqué par `echo $JOURNAL_API` |
