# 04 — Profil sportif

> Version : 0.4.0, complétée en 0.6.0 (PRF-07 à PRF-11). Tests manuels : [04](../tests-manuels/04_profil-sportif.md).

## Besoin

Les calculs dépendent de la personne : son âge, sa fréquence cardiaque maximale, sa façon de
mesurer. Elle doit pouvoir donner ces informations, ou dire qu'elle ne les connaît pas, sans
fausser son historique en changeant d'avis.

## Parcours

1. La personne ouvre son profil. Si elle n'en a pas, le site propose de le remplir.
2. Elle choisit sa mesure principale et sa méthode de charge, puis donne ses données
   physiques si elle le souhaite.
3. Le site montre la fréquence maximale utilisée, et précise si elle est estimée.

## Informations

| Information | Valeurs acceptées | Peut rester vide |
|---|---|---|
| Mesure principale | Au repos, orthostatique | non |
| Méthode de charge | Variabilité (`hrv`), Banister, effort ressenti (`rpe`) | non |
| Sexe | Homme, femme | oui |
| Année de naissance | De 18 à 100 ans dans l'année | oui |
| Taille | 100 à 250 cm | oui |
| Poids | 25 à 300 kg | oui |
| Fréquence cardiaque maximale | 100 à 230 bpm | oui |
| Fréquence cardiaque au repos | 25 à 120 bpm, sous la maximale | oui |

## Règles

| Règle | Description | Vérifiée par |
|---|---|---|
| **PRF-01** | Il faut un compte approuvé et les trois accords obligatoires ([ACC-08](02_accords-et-donnees.md#accords)) pour enregistrer son profil. | auto, manuel |
| **PRF-02** | Le profil est toujours envoyé en entier. Une information oubliée est refusée, pour ne pas effacer une valeur par erreur. | auto, manuel |
| **PRF-03** | Une valeur hors des limites du tableau est refusée et rien ne change. | auto, manuel |
| **PRF-04** | Si la fréquence maximale est vide, elle est estimée à partir de l'année de naissance. Sans année de naissance, il n'y a pas d'estimation. | auto, manuel |
| **PRF-05** | L'estimation n'est jamais enregistrée : elle suit l'âge et ne peut pas être prise pour une valeur mesurée. | auto, manuel |
| **PRF-06** | L'origine de la fréquence maximale est indiquée : saisie, estimée, test de terrain ou observée. Renvoyer la même valeur garde son origine. | auto, manuel |
| **PRF-07** | La méthode de charge, la mesure principale, les deux fréquences cardiaques et le sexe servent à calculer les charges d'entraînement. Si l'un change, **toutes les charges sont recalculées** avec le profil, en une seule opération : tout change, ou rien. Les scores de forme ne changent pas. | auto |
| **PRF-09** | Si une charge déjà calculée doit changer ou disparaître, la demande est d'abord refusée avec le nombre de séances concernées. Elle est acceptée une fois confirmée (`recalculate`). | auto, manuel |
| **PRF-10** | Aucune confirmation n'est demandée si les charges existantes ne bougent pas, ou si le changement donne seulement leur charge à des séances en attente. | auto, manuel |
| **PRF-11** | Une séance garde ses propres données : revenir à l'ancien profil redonne les anciennes charges. | auto |
| **PRF-08** | L'année de naissance, la taille et le poids se modifient librement à tout moment : ils ne changent aucune charge. | auto, manuel |

## Refus

| Situation | Statut | Code | Règle |
|---|---|---|---|
| Compte non approuvé | 403 | `account_pending`, `account_rejected`, `account_suspended` | PRF-01 |
| Accord manquant | 403 | `consent_required` | PRF-01 |
| Information oubliée ou hors limites | 422 | — | PRF-02, PRF-03 |
| Des charges existantes changeraient ; `workouts` donne le nombre de séances, de charges modifiées et de charges perdues | 409 | `recalculation_required` | PRF-09 |

## Hors périmètre

- Trouver la fréquence maximale par un test ou une séance : à venir.
