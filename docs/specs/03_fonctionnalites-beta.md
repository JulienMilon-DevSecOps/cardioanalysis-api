# 03 — Fonctionnalités et questionnaire bêta

> Version : 0.3.0. Tests manuels : [03](../tests-manuels/03_fonctionnalites-beta.md).

## Besoin

L'administrateur veut essayer une nouveauté seul, puis l'ouvrir aux testeurs, et la couper
aussitôt en cas de problème, sans nouvelle mise en ligne. Il veut aussi mieux connaître les
testeurs, sans leur poser de question de santé.

## Parcours

**Fonctionnalité.** Une nouveauté arrive fermée. L'administrateur l'ouvre pour lui, vérifie,
puis l'ouvre à tous. Le site construit son menu avec les fonctionnalités ouvertes.

**Questionnaire.** Après l'inscription, le site propose 7 questions facultatives. La personne
peut changer ou effacer ses réponses.

## États d'une fonctionnalité

| État | Qui peut l'utiliser |
|---|---|
| `off` | Personne |
| `admin` | Les administrateurs |
| `beta` | Tous les comptes approuvés, avec un badge « bêta » sur le site |
| `all` | Tous les comptes approuvés |

## Règles

### Fonctionnalités

| Règle | Description | Vérifiée par |
|---|---|---|
| **FCT-01** | L'état décide qui peut utiliser une fonctionnalité, selon le tableau ci-dessus. | auto, manuel |
| **FCT-02** | Une exception ouvre ou ferme une fonctionnalité pour un seul compte approuvé. Elle passe avant l'état. | auto, manuel |
| **FCT-03** | Un changement s'applique à la demande suivante. | auto, manuel |
| **FCT-04** | L'export des données personnelles (`data.export`) est toujours ouvert. Il ne peut être ni coupé, ni limité par une exception. | auto, manuel |
| **FCT-05** | L'administration, le compte, les accords, le questionnaire et la suppression ne dépendent d'aucune fonctionnalité : tout couper ne bloque personne. | auto |
| **FCT-06** | Une fonctionnalité inconnue est fermée. | auto |
| **FCT-07** | Chacun voit la liste de celles qui lui sont ouvertes. Seuls les administrateurs voient les autres. | auto, manuel |
| **FCT-08** | Chaque changement est inscrit au journal. Répéter le même état n'y ajoute rien. | auto, manuel |

### Questionnaire

| Règle | Description | Vérifiée par |
|---|---|---|
| **FCT-09** | Toutes les questions sont facultatives. Aucune ne porte sur la santé. | auto |
| **FCT-10** | Seules les réponses prévues sont acceptées, pour la version en vigueur du questionnaire. | auto, manuel |
| **FCT-11** | Deux attentes au plus. « Aucun capteur » ne se combine pas avec un capteur. Les textes libres font 50 caractères visibles au plus et accompagnent seulement la réponse qui les demande. | auto, manuel |
| **FCT-12** | Il y a un seul jeu de réponses par personne. Répondre à nouveau le remplace en entier et garde la date de la première réponse. | auto, manuel |
| **FCT-13** | La personne peut effacer ses réponses. Répéter l'effacement est sans effet. | auto, manuel |
| **FCT-14** | Les réponses sont visibles par la personne et par les administrateurs. | auto, manuel |
| **FCT-15** | Les comptes en attente et approuvés peuvent répondre. Les comptes refusés et suspendus ne le peuvent pas. | auto |

Les questions et leurs réponses possibles sont dans le
[README](../../README.md#beta-survey).

## Refus

| Situation | Statut | Code | Règle |
|---|---|---|---|
| Fonctionnalité fermée pour ce compte | 403 | `feature_disabled` | FCT-01, FCT-02 |
| Compte non approuvé | 403 | `account_pending`, `account_rejected`, `account_suspended` | FCT-01, FCT-15 |
| Pas administrateur | 403 | `admin_only` | FCT-07 |
| Fonctionnalité ou compte inconnu, dans l'administration | 404 | `feature_not_found`, `account_not_found` | FCT-02 |
| Fonctionnalité verrouillée | 409 | `feature_locked` | FCT-04 |
| Version du questionnaire dépassée | 422 | `survey_version_mismatch` | FCT-10 |
| Réponse non prévue | 422 | — | FCT-10, FCT-11 |
| Questionnaire non configuré | 503 | `survey_unavailable` | FCT-10 |

## Hors périmètre

- Statistiques sur les réponses : à venir.
- L'export lui-même : `data.export` est réservé, mais la route n'existe pas encore.
