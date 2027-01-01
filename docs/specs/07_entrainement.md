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

## Séances

| Règle | Description | Vérifiée par |
|---|---|---|
| **ENT-05** | Il faut un compte approuvé et la fonctionnalité « Entraînement : séances et charge » (`training.sessions`). | auto |
| **ENT-06** | Créer ou modifier une séance demande les trois accords obligatoires (ACC-08). Les lire et les supprimer, non. | auto |
| **ENT-07** | Chacun ne voit et ne change que ses séances. Celle d'une autre personne est refusée comme une séance qui n'existe pas. | auto |
| **ENT-08** | Une séance a un **jour** (depuis 2000, pas à venir, avec la même tolérance que l'import, IMP-13), un **sport** de la liste et une **durée** (plus de 0, jusqu'à 1 440 minutes). | auto |
| **ENT-09** | Sont facultatifs : la fréquence cardiaque moyenne (30 à 250), l'effort ressenti (entier de 0 à 10) et des notes (1 000 caractères, retours à la ligne permis). Des notes vides ne sont pas enregistrées. | auto |
| **ENT-10** | La même séance (jour, sport et durée) n'est enregistrée deux fois qu'après confirmation (`allow_duplicate`) : un double envoi est donc sans effet. | auto |
| **ENT-11** | Modifier ne change que les champs envoyés. Une valeur vide efface un champ facultatif ; le jour, le sport et la durée ne s'effacent pas. | auto |
| **ENT-12** | La suppression est définitive. | auto |

## Charge d'une séance

| Règle | Description | Vérifiée par |
|---|---|---|
| **ENT-13** | La charge est calculée par cardiolab, avec la **méthode du profil**. Une charge envoyée est ignorée. Sans profil, rien n'est enregistré : la méthode doit être choisie. | auto |
| **ENT-14** | S'il manque une donnée à cette méthode, la séance est enregistrée **en attente** : pas de charge, et la liste de ce qui manque. Une autre méthode n'est jamais utilisée à la place. | auto |
| **ENT-15** | Avec la méthode Banister, seule la FC max **enregistrée** dans le profil compte, pas celle estimée avec l'âge. | auto |
| **ENT-16** | Avec la méthode « forme du matin », la charge utilise le score du jour de la séance, pour la mesure principale. Elle se calcule seule quand cette mesure est importée, même après la séance. | auto |
| **ENT-17** | Toute modification recalcule la charge. Un aperçu la donne avant l'enregistrement, sans rien écrire. | auto |

## Liste des séances

| Règle | Description | Vérifiée par |
|---|---|---|
| **ENT-18** | De la plus récente à la plus ancienne, par pages de 30 (100 au plus). Filtres : sport, période (bornes comprises), séances en attente ou non. | auto |
| **ENT-19** | Les anciennes séances, sans sport, sans durée ou sans heure, restent lisibles. | auto |

## Refus

| Situation | Statut | Code | Règle |
|---|---|---|---|
| Compte non approuvé | 403 | `account_pending`, `account_rejected`, `account_suspended` | ENT-04, ENT-05 |
| Fonctionnalité fermée | 403 | `feature_disabled` | ENT-05 |
| Accord obligatoire manquant | 403 | `consent_required` | ENT-06 |
| Séance inconnue, ou d'une autre personne | 404 | `workout_not_found` | ENT-07 |
| Profil sportif absent | 409 | `profile_required` | ENT-13 |
| Séance déjà enregistrée ; `workout` la donne | 409 | `workout_exists` | ENT-10 |
| Jour à venir | 422 | `future_date` | ENT-08 |
| Début après la fin | 422 | `invalid_period` | ENT-18 |

## Hors périmètre

- Ajouter ses propres sports.
- Recalcul de toutes les charges quand le profil change : spec [04](04_profil-sportif.md), `PRF-07`.
- Import d'un fichier de séance : spec [05](05_import-et-mesures.md), `IMP-61` à `IMP-67`.
- Fatigue et forme de fond : issues suivantes de la 0.6.0.
