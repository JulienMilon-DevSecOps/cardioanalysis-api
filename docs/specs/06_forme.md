# 06 — Forme

> Version : 0.5.0, en cours (#11, corrigée avec #12 ; complétée par #12, #55 et #56). Tests manuels : à la
> clôture de la version (#57).

## Besoin

Le sportif veut savoir si son organisme est dans son état habituel. Il le juge par rapport à
**sa** normale, pas à celle des autres : la normale doit être celle que le score du matin
utilise, sans écart possible entre les deux.

## Normale personnelle

| Règle | Description | Vérifiée par |
|---|---|---|
| **FOR-01** | La normale est calculée sur les mesures de la **mesure principale** du profil (au repos par défaut). Pour le test orthostatique, seule la phase allongée compte, comme pour le score. | auto |
| **FOR-02** | La normale couvre les **28 jours avant le jour demandé**, comme le score. La mesure de ce jour n'en fait pas partie : c'est elle que l'on compare. Après une longue pause, la normale se vide et le score revient à 50. | auto |
| **FOR-03** | Les mesures de qualité médiocre (`poor`) ne comptent ni dans les valeurs, ni dans le nombre de mesures. | auto |
| **FOR-04** | La normale est **prête** à partir de **6 mesures** dans ces 28 jours : le premier score personnel arrive donc à la **7e mesure** du même type, même sans mesurer tous les jours. Avant, les valeurs déjà disponibles sont données. Les nombres 28 et 6 viennent de cardiolab. | auto |
| **FOR-05** | Sans mesure, la réponse est vide mais réussie : rien n'est prêt, les valeurs sont nulles. | auto |
| **FOR-06** | Seules les mesures de la personne connectée sont lues. | auto |
| **FOR-07** | Il faut un compte approuvé et la fonctionnalité « Forme du jour » (`readiness`). | auto |
| **FOR-08** | Les valeurs ne sont pas arrondies ; l'arrondi relève de l'affichage. | auto |
| **FOR-09** | L'API ne connaît pas le fuseau horaire de la personne : le site envoie son jour. Sans jour, c'est aujourd'hui en temps universel. Un jour à venir est refusé, avec la même tolérance que l'import (IMP-13). | auto |

Valeurs données : moyenne et écart-type du RMSSD, moyenne du lnRMSSD, fréquence cardiaque
moyenne, jour demandé, nombre de jours couverts, nombre de mesures utilisées et nécessaires,
première et dernière date.
L'écart-type demande au moins deux mesures.

## Refus

| Situation | Statut | Code | Règle |
|---|---|---|---|
| Compte non approuvé | 403 | `account_pending`, `account_rejected`, `account_suspended` | FOR-07 |
| Fonctionnalité fermée | 403 | `feature_disabled` | FOR-07 |
| Jour à venir | 422 | `future_date` | FOR-09 |

## Hors périmètre

- Choisir la période : la normale ne serait plus celle du score.
- Score du jour et historique (#12), stabilité (#55), export (#56) : à venir dans cette spec.
