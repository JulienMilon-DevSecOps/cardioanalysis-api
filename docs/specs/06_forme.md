# 06 — Forme

> Version : 0.5.0, en cours (#11 ; complétée par #12, #55 et #56). Tests manuels : à la
> clôture de la version (#57).

## Besoin

Le sportif veut savoir si son organisme est dans son état habituel. Il le juge par rapport à
**sa** normale, pas à celle des autres : la normale doit être celle que le score du matin
utilise, sans écart possible entre les deux.

## Normale personnelle

| Règle | Description | Vérifiée par |
|---|---|---|
| **FOR-01** | La normale est calculée sur les mesures de la **mesure principale** du profil (au repos par défaut). Pour le test orthostatique, seule la phase allongée compte, comme pour le score. | auto |
| **FOR-02** | La fenêtre compte des **mesures**, pas des jours : les 7 dernières, même espacées. Après une pause, elle remonte plus loin dans le temps ; la période couverte est donnée. Le nombre 7 est celui de cardiolab, que l'API ne fixe pas. | auto |
| **FOR-03** | Les mesures de qualité médiocre (`poor`) ne comptent ni dans les valeurs, ni dans le nombre de mesures. | auto |
| **FOR-04** | La normale est **prête** quand la fenêtre est pleine : c'est à la 7e mesure du même type que le score devient personnel. Avant, les valeurs déjà disponibles sont données. | auto |
| **FOR-05** | Sans mesure, la réponse est vide mais réussie : rien n'est prêt, les valeurs sont nulles. | auto |
| **FOR-06** | Seules les mesures de la personne connectée sont lues. | auto |
| **FOR-07** | Il faut un compte approuvé et la fonctionnalité « Forme du jour » (`readiness`). | auto |
| **FOR-08** | Les valeurs ne sont pas arrondies ; l'arrondi relève de l'affichage. | auto |

Valeurs données : moyenne et écart-type du RMSSD, moyenne du lnRMSSD, fréquence cardiaque
moyenne, taille de la fenêtre, nombre de mesures utilisées, première et dernière date.
L'écart-type demande au moins deux mesures.

## Refus

| Situation | Statut | Code | Règle |
|---|---|---|---|
| Compte non approuvé | 403 | `account_pending`, `account_rejected`, `account_suspended` | FOR-07 |
| Fonctionnalité fermée | 403 | `feature_disabled` | FOR-07 |

## Hors périmètre

- Choisir la taille de la fenêtre : la normale ne serait plus celle du score.
- Score du jour et historique (#12), stabilité (#55), export (#56) : à venir dans cette spec.
