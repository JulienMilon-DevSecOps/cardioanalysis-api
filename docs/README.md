# Documentation de cardioanalysis-api

Cette documentation est en français. Le [README](../README.md) et le
[CHANGELOG](../CHANGELOG.md) sont en anglais.

| Je cherche | Où |
|---|---|
| Ce que fait l'API, règle par règle | [Spécifications](#spécifications-fonctionnelles) |
| Vérifier une fonction à la main | [Tests manuels](#tests-manuels) |
| Développer dans ce projet | [Développement](#développement) |
| Les routes, leurs champs et leurs réponses | [README](../README.md#api-reference), ou `/docs` sur une API démarrée |

## Spécifications fonctionnelles

| Spec | Règles | Contenu | État |
|---|---|---|---|
| [01 Comptes et accès](specs/01_comptes-et-acces.md) | `CPT` | Inscription, statuts, liste d'attente, administration, e-mails | validée |
| [02 Accords et données personnelles](specs/02_accords-et-donnees.md) | `ACC` | Accords RGPD, suppression du compte, journaux | validée |
| [03 Fonctionnalités et questionnaire bêta](specs/03_fonctionnalites-beta.md) | `FCT` | Ouvrir ou couper une fonctionnalité, questionnaire | validée |
| [04 Profil sportif](specs/04_profil-sportif.md) | `PRF` | Mesure principale, méthode de charge, données physiques | validée |
| [05 Import et mesures](specs/05_import-et-mesures.md) | `IMP` | Aperçu, import (dont Garmin), liste, détail, suppression, export CSV et graphiques des mesures | validée |
| [06 Forme](specs/06_forme.md) | `FOR` | Normale personnelle, score du jour et historique, stabilité | validée |
| [07 Entraînement](specs/07_entrainement.md) | `ENT` | Liste des sports, séances et charge d'une séance | en cours |

### Comment les lire

Chaque spec suit le même plan : besoin, parcours, règles, refus, hors périmètre.

- **Une règle = un numéro**, par exemple `IMP-11`. Les tests, les issues et le site peuvent
  le citer. Un numéro supprimé n'est jamais réutilisé.
- **Vérifiée par** dit comment on s'assure que la règle est respectée :
  - **auto** : un test automatique, lancé par `pytest` ;
  - **manuel** : une commande de la page de tests manuels, qui cite le numéro de la règle ;
  - **non testée** : rien ne la vérifie encore.
- La spec décrit **ce que l'utilisateur obtient**. Les détails techniques restent dans le
  README.

### Comment les faire évoluer

1. Écrire ou modifier les règles **avant** le code, et les faire valider.
2. Coder, puis tester chaque règle.
3. Compléter la colonne « Vérifiée par ».

## Tests manuels

Commencer par la [préparation](tests-manuels/00_preparation.md).

| Page | Spec |
|---|---|
| [01 Comptes et accès](tests-manuels/01_comptes-et-acces.md) | [01](specs/01_comptes-et-acces.md) |
| [02 Accords et données personnelles](tests-manuels/02_accords-et-donnees.md) | [02](specs/02_accords-et-donnees.md) |
| [03 Fonctionnalités et questionnaire bêta](tests-manuels/03_fonctionnalites-beta.md) | [03](specs/03_fonctionnalites-beta.md) |
| [04 Profil sportif](tests-manuels/04_profil-sportif.md) | [04](specs/04_profil-sportif.md) |
| [05 Import et mesures](tests-manuels/05_import-et-mesures.md) | [05](specs/05_import-et-mesures.md) |
| [06 Forme et export](tests-manuels/06_forme.md) | [06](specs/06_forme.md), [05](specs/05_import-et-mesures.md) |

## Développement

Pour commencer : [environnement local](developpement/05_environnement-local.md), puis
[écrire une route](developpement/02_ecrire-une-route.md).

| Page | Contenu |
|---|---|
| [01 Architecture](developpement/01_architecture.md) | Rôle de chaque couche, règles d'import |
| [02 Écrire une route](developpement/02_ecrire-une-route.md) | Étapes, dépendances, erreurs, conventions, fichiers reçus |
| [03 Authentification](developpement/03_authentification.md) | Clients Keycloak, contenu d'un jeton |
| [04 Base et migrations](developpement/04_base-et-migrations.md) | Écrire une migration, mettre à jour cardiolab |
| [05 Environnement local](developpement/05_environnement-local.md) | Premier lancement, stack, fichiers `.env` |
| [06 Tests](developpement/06_tests.md) | Écrire un test, vérifier avant de pousser |
| [07 Dépendances](developpement/07_dependances.md) | Utiliser uv |
| [08 Workflow](developpement/08_workflow.md) | Branches, commits, versions, dépôt public |
| [09 Dépannage](developpement/09_depannage.md) | Erreurs fréquentes |
| [10 Décisions](developpement/10_decisions.md) | Choix et raisons |
