# 06 — Forme

> Version : 0.5.0. Tests manuels : [06](../tests-manuels/06_forme.md).

## Besoin

Le sportif veut savoir si son organisme est dans son état habituel. Il le juge par rapport à
**sa** normale, pas à celle des autres : la normale doit être celle que le score du matin
utilise, sans écart possible entre les deux.

## Normale personnelle

| Règle | Description | Vérifiée par |
|---|---|---|
| **FOR-01** | La normale est calculée sur les mesures de la **mesure principale** du profil (au repos par défaut). Pour le test orthostatique, seule la phase allongée compte, comme pour le score. | auto, manuel |
| **FOR-02** | La normale couvre les **28 jours avant le jour demandé**, comme le score. La mesure de ce jour n'en fait pas partie : c'est elle que l'on compare. Après une longue pause, la normale se vide et le score revient à 50. | auto, manuel |
| **FOR-03** | Les mesures de qualité médiocre (`poor`) ne comptent ni dans les valeurs, ni dans le nombre de mesures. | auto |
| **FOR-04** | La normale est **prête** à partir de **6 mesures** dans ces 28 jours : le premier score personnel arrive donc à la **7e mesure** du même type, même sans mesurer tous les jours. Avant, les valeurs déjà disponibles sont données. Les nombres 28 et 6 viennent de cardiolab. | auto, manuel |
| **FOR-05** | Sans mesure, la réponse est vide mais réussie : rien n'est prêt, les valeurs sont nulles. | auto, manuel |
| **FOR-06** | Seules les mesures de la personne connectée sont lues. | auto |
| **FOR-07** | Il faut un compte approuvé et la fonctionnalité « Forme du jour » (`readiness`). | auto, manuel |
| **FOR-08** | Les valeurs ne sont pas arrondies ; l'arrondi relève de l'affichage. | auto |
| **FOR-09** | L'API ne connaît pas le fuseau horaire de la personne : le site envoie son jour. Sans jour, c'est aujourd'hui en temps universel. Un jour à venir est refusé, avec la même tolérance que l'import (IMP-13). | auto, manuel |

Valeurs données : moyenne et écart-type du RMSSD, moyenne du lnRMSSD, fréquence cardiaque
moyenne, jour demandé, nombre de jours couverts, nombre de mesures utilisées et nécessaires,
première et dernière date.
L'écart-type demande au moins deux mesures.

## Score du jour et historique

Le score du matin va de 0 à 100 ; 50 est l'état habituel. Il est calculé et enregistré à
l'import (spec 05) ; ces routes le lisent.

| Règle | Description | Vérifiée par |
|---|---|---|
| **FOR-10** | Le score donné est celui **enregistré**, jamais recalculé à la lecture. Un import ou une suppression le met à jour (IMP-40). | auto, manuel |
| **FOR-11** | Seule la **mesure principale** du profil est lue. Pour le test orthostatique, le score est celui de la phase allongée. | auto, manuel |
| **FOR-12** | La **zone** est un code de cardiolab, d'après le score exact, non arrondi. Le libellé et la recommandation sont écrits par le site. | auto, manuel |
| **FOR-13** | Un score est **personnel** (`personal`) s'il y a au moins 6 mesures, hors qualité médiocre, dans les 28 jours précédents. Sinon il vaut 50 par défaut. | auto, manuel |
| **FOR-14** | Un jour **sans mesure** donne une réponse réussie, sans score, avec la dernière mesure d'avant ce jour s'il y en a une. | auto, manuel |
| **FOR-15** | L'historique a un point par jour mesuré, du plus ancien au plus récent ; les jours sans mesure sont absents. Une période sans mesure donne une liste vide. | auto, manuel |
| **FOR-16** | La période est obligatoire, bornes comprises, de **366 jours** au plus. | auto, manuel |
| **FOR-17** | Les mesures de qualité médiocre restent visibles, avec leur qualité. | auto |
| **FOR-18** | Les **4 composantes** (lnRMSSD, FC de repos, tendance de la semaine, DFA α1) sont des scores de 0 à 100, donnés avec leur poids. Elles sont calculées à la lecture, avec le même résultat que sur tout l'historique : toujours pour le score du jour, sur demande pour l'historique. | auto, manuel |

Le total des composantes est le score enregistré, sauf pour une ancienne mesure sans
intervalles RR : son score n'est plus recalculé et peut venir d'une version précédente.

## Stabilité

La stabilité dit si la variabilité de la **semaine** est dans la zone habituelle de la
personne, et si elle est régulière d'un jour à l'autre. cardiolab calcule la série et ses
seuils (Plews et al. 2012, 2013 ; Buchheit 2014) ; l'API n'en fixe aucun.

| Règle | Description | Vérifiée par |
|---|---|---|
| **FOR-19** | Il y a un point par jour mesuré : valeur du jour, moyenne et variation sur 7 jours, zone habituelle, seuil de variation et état. La série est celle de cardiolab sur **tout l'historique** : le début de la période demandée est comparé aux jours d'avant. | auto, manuel |
| **FOR-20** | L'**état** est un code : `coping` (moyenne au-dessus de la zone), `normal` (dedans), `maladaptation` (en dessous), `overreaching_risk` (en dessous, avec une variation plus forte que d'habitude). Le site écrit le texte, qui n'est **jamais un diagnostic**. | auto, manuel |
| **FOR-21** | L'état demande 3 mesures sur les 7 derniers jours et 6 dans les 28 jours d'avant ; en mesurant chaque jour, il arrive donc à la **13e mesure**. Sans cela, il est nul, comme les valeurs qui manquent. La réponse donne le nombre de mesures et les minimums. | auto, manuel |
| **FOR-22** | Une mesure de qualité médiocre n'a **pas de point** : cardiolab l'écarte. Elle reste visible dans l'historique du score (FOR-17). | auto |
| **FOR-23** | Seule la mesure principale est lue (FOR-11). La période suit les règles de l'historique du score (FOR-15, FOR-16). | auto, manuel |
| **FOR-24** | La stabilité a sa propre fonctionnalité, « Forme : stabilité » (`readiness.stability`) : elle s'ouvre à part de « Forme du jour ». | auto, manuel |

## Refus

| Situation | Statut | Code | Règle |
|---|---|---|---|
| Compte non approuvé | 403 | `account_pending`, `account_rejected`, `account_suspended` | FOR-07 |
| Fonctionnalité fermée | 403 | `feature_disabled` | FOR-07, FOR-24 |
| Jour à venir | 422 | `future_date` | FOR-09 |
| Début après la fin | 422 | `invalid_period` | FOR-16 |
| Plus de 366 jours | 422 | `period_too_long` | FOR-16 |

## Hors périmètre

- Choisir la période : la normale ne serait plus celle du score.
- Signaux de vigilance ; séances sur le graphique (V-0.6.0).
- Export CSV des mesures : spec [05](05_import-et-mesures.md), `IMP-56` à `IMP-60`.
