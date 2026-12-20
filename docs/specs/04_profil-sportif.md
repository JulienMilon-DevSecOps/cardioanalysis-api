# 04 — Profil sportif

> Version : 0.4.0, en cours. Tests manuels : [04](../tests-manuels/04_profil-sportif.md).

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
| **PRF-07** | La mesure principale et la méthode de charge se changent librement tant qu'il n'y a aucune séance d'entraînement. Ensuite, elles sont verrouillées, car les charges enregistrées ne correspondraient plus. | auto, manuel |
| **PRF-08** | Les données physiques restent modifiables à tout moment. | auto, manuel |

## Refus

| Situation | Statut | Code | Règle |
|---|---|---|---|
| Compte non approuvé | 403 | `account_pending`, `account_rejected`, `account_suspended` | PRF-01 |
| Accord manquant | 403 | `consent_required` | PRF-01 |
| Information oubliée ou hors limites | 422 | — | PRF-02, PRF-03 |
| Choix verrouillé | 409 | `recalculation_required` | PRF-07 |

## Hors périmètre

- Changer de méthode de charge avec un recalcul de l'historique : version 0.6.0.
- Trouver la fréquence maximale par un test ou une séance : à venir.
