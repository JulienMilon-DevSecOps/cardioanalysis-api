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

## Fatigue, forme de fond et fraîcheur

| Règle | Description | Vérifiée par |
|---|---|---|
| **ENT-20** | La **fatigue** (ATL, environ 7 jours), la **forme de fond** (CTL, environ 42 jours) et la **fraîcheur** (TSB, la différence) sont calculées par cardiolab à la lecture. Elles suivent donc toute séance ajoutée, changée ou supprimée. | auto |
| **ENT-21** | Les courbes ont un point par jour, repos compris, de la première séance jusqu'à la fin demandée : la fatigue baisse pendant le repos. Tout l'historique compte, même si la période commence plus tard. | auto |
| **ENT-22** | La fraîcheur est aussi donnée en % de la forme de fond, avec une des 5 zones de cardiolab. Elle n'est pas donnée pendant les **42 premiers jours**, le temps que la forme de fond se construise. | auto |
| **ENT-23** | L'état d'un jour ajoute la tendance de la forme de fond sur 7 jours. Elle n'est pas donnée avant 8 jours d'historique. | auto |
| **ENT-24** | Les totaux portent sur les **7 derniers jours**, le jour demandé compris : charge, durée, nombre de séances, séances en attente. | auto |
| **ENT-25** | Les totaux par semaine vont du lundi au dimanche, en entier, au total et par sport. Une semaine sans séance est donnée, à 0. Une séance sans sport est comptée dans « Autre ». | auto |
| **ENT-26** | Une séance **en attente** compte dans la durée et le nombre, pas dans la charge. Les courbes sont alors trop basses, et le nombre de séances en attente permet de le dire. | auto |
| **ENT-27** | Une période compte 366 jours au plus et ne finit pas dans l'avenir : il faudrait supposer des jours sans séance. | auto |
| **ENT-28** | Sans séance, la réponse est vide, pas une erreur. Même accès que les séances (ENT-05), sans accord demandé pour lire. | auto |

## Détail d'une séance

| Règle | Description | Vérifiée par |
|---|---|---|
| **ENT-29** | Le détail explique la charge : méthode du profil, valeurs utilisées, ce qui manque et valeurs intermédiaires de cardiolab. Rien n'est expliqué sans profil, ou si une ancienne valeur est impossible. | auto |
| **ENT-30** | L'explication est refaite avec le profil et le score **actuels**. Si elle ne redonne pas la charge enregistrée, la réponse le dit, et la charge enregistrée n'est pas changée. | auto |
| **ENT-31** | L'effet compare **le même jour, sans puis avec la séance** : fatigue, forme de fond et fraîcheur. Les autres séances du jour comptent des deux côtés. Une séance en attente n'a pas d'effet. | auto |
| **ENT-32** | Le détail donne le score de forme du matin et celui du **lendemain exact**, pour la mesure principale, s'ils existent. | auto |
| **ENT-33** | Ces scores sont absents si la fonctionnalité « Forme du jour » (`readiness`) est fermée. Le reste du détail demande seulement `training.sessions`. | auto |

## Calendrier

| Règle | Description | Vérifiée par |
|---|---|---|
| **ENT-34** | Le calendrier donne **tous les jours** de la période, même vides : types de mesure, score de la mesure principale, séances dans l'ordre de la journée. Mêmes limites de période que les courbes (ENT-27). | auto |
| **ENT-35** | Un matin est mesuré quel que soit le type de mesure et la qualité du signal : on montre l'assiduité. | auto |
| **ENT-36** | La **régularité** est la part des matins mesurés. Elle se compte depuis la toute première mesure, si elle tombe dans la période : personne n'est jugé sur les jours d'avant. Sans mesure, elle n'est pas donnée. | auto |
| **ENT-37** | Il faut un compte approuvé, sans fonctionnalité à ouvrir, comme pour la liste des mesures. | auto |
| **ENT-38** | Les scores sont absents si « Forme du jour » (`readiness`) est fermée, et les séances si `training.sessions` l'est. « Fermé » se distingue de « aucune séance ». | auto |

## Refus

| Situation | Statut | Code | Règle |
|---|---|---|---|
| Compte non approuvé | 403 | `account_pending`, `account_rejected`, `account_suspended` | ENT-04, ENT-05 |
| Fonctionnalité fermée | 403 | `feature_disabled` | ENT-05 |
| Accord obligatoire manquant | 403 | `consent_required` | ENT-06 |
| Séance inconnue, ou d'une autre personne | 404 | `workout_not_found` | ENT-07 |
| Profil sportif absent | 409 | `profile_required` | ENT-13 |
| Séance déjà enregistrée ; `workout` la donne | 409 | `workout_exists` | ENT-10 |
| Jour à venir | 422 | `future_date` | ENT-08, ENT-27 |
| Début après la fin | 422 | `invalid_period` | ENT-18, ENT-27 |
| Période de plus de 366 jours | 422 | `period_too_long` | ENT-27 |

## Hors périmètre

- Ajouter ses propres sports.
- Recalcul de toutes les charges quand le profil change : spec [04](04_profil-sportif.md), `PRF-07`.
- Import d'un fichier de séance : spec [05](05_import-et-mesures.md), `IMP-61` à `IMP-67`.
- Courbe de fréquence cardiaque d'une séance et analyses : version 0.8.0.
