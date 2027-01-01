# 07 — Entraînement

> Version : 0.6.0, en cours. Pages de tests manuels : à la clôture de la version.

## Besoin

Le sportif note ses séances et suit sa charge d'entraînement. Chaque séance a un sport, choisi
dans une liste commune au site et à l'application mobile.

## Sports

| Règle | Description | Vérifiée par |
|---|---|---|
| **ENT-01** | La liste des sports est celle de cardiolab, dans le même ordre, « Autre » en dernier. L'API n'ajoute et ne retire rien. | auto |
| **ENT-02** | Chaque sport a un **code stable**, celui enregistré avec une séance, un libellé en français et en anglais, une famille et une couleur pour les graphiques. | auto |
| **ENT-03** | Les familles sont données avec leurs libellés, pour grouper la liste. | auto |
| **ENT-04** | Il faut un compte approuvé, sans fonctionnalité à ouvrir : la liste ne contient aucune donnée personnelle. | auto |

## Refus

| Situation | Statut | Code | Règle |
|---|---|---|---|
| Compte non approuvé | 403 | `account_pending`, `account_rejected`, `account_suspended` | ENT-04 |

## Hors périmètre

- Ajouter ses propres sports.
