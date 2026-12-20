# 05 — Import et mesures

> Version : 0.4.0, en cours. Tests manuels : [05](../tests-manuels/05_import-et-mesures.md).

## Besoin

Un sportif mesure sa variabilité cardiaque avec une ceinture et une application. Il veut
envoyer le fichier obtenu et voir son résultat, sans savoir quel est son format, sans
effacer une mesure par erreur, et sans que son fichier soit conservé.

## Parcours

1. Le sportif choisit un fichier.
2. Le site demande un **aperçu** : format, type de mesure probable, durée, qualité.
3. Le sportif confirme le type et la date.
4. Le site envoie à nouveau le fichier, pour l'**import**.
5. Si une mesure existe déjà ce jour-là, le site montre l'ancienne et demande confirmation.
6. Le sportif voit son résultat.

## Règles

### Accès

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-01** | Il faut un compte approuvé et la fonctionnalité `import.polar` ouverte pour ce compte. | auto, manuel |
| **IMP-02** | L'import exige les trois accords obligatoires ([ACC-08](02_accords-et-donnees.md#accords)). L'aperçu ne les exige pas, car il n'enregistre rien. | auto, manuel |
| **IMP-03** | Une mesure est toujours enregistrée pour l'utilisateur connecté, jamais pour un autre. | auto |

### Fichier

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-04** | Deux formats sont acceptés : un texte avec un intervalle RR par ligne, ou un CSV avec une colonne RR. Le format est reconnu d'après le contenu, pas d'après l'extension. | auto, manuel |
| **IMP-05** | La taille maximale est de 10 Mo par défaut. Au-delà, la réception s'arrête sans lire la suite. | auto, manuel |
| **IMP-06** | Un fichier de plus de 10 000 lignes est refusé, soit environ 2 h 30 au repos. | auto, manuel |
| **IMP-07** | Le fichier n'est jamais conservé, même après une erreur. Son nom n'est ni enregistré, ni journalisé, ni renvoyé. | auto, manuel |

### Aperçu

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-08** | L'aperçu n'enregistre rien. | manuel |
| **IMP-09** | Il propose un type : au repos, orthostatique, séance ou inconnu. C'est une suggestion : le sportif décide. | auto, manuel |
| **IMP-10** | Si le fichier ne contient pas de date, la date est vide. Le site la demande, sans proposer celle du jour comme si elle venait du fichier. | auto, manuel |
| **IMP-11** | La qualité est évaluée après correction des battements anormaux, comme à l'import. | auto |

### Import d'une mesure au repos

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-12** | Seules les mesures au repos peuvent être importées. | auto, manuel |
| **IMP-13** | La date va du 1er janvier 2000 à aujourd'hui. « Aujourd'hui » tient compte du fuseau horaire le plus avancé, pour ne bloquer personne. | auto, manuel |
| **IMP-14** | L'enregistrement dure au moins 1 minute, battements impossibles retirés, et compte au plus 2 000 battements, soit environ 30 minutes. | auto, manuel |
| **IMP-15** | Le signal doit être un rythme cardiaque exploitable. Un signal parfaitement plat est refusé. | auto, manuel |
| **IMP-16** | Il y a une seule mesure au repos par jour. Si le jour est pris, l'import est refusé, l'ancienne mesure est montrée et rien ne change. | auto, manuel |
| **IMP-17** | L'ancienne mesure est remplacée seulement si la demande le confirme. Confirmer alors que le jour est libre crée simplement la mesure. | auto, manuel |
| **IMP-18** | Les résultats et les intervalles RR sont enregistrés. | auto, manuel |

### Score

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-19** | Le score va de 0 à 100 et compare la mesure aux jours précédents. Il reste à 50 tant qu'il y a moins de 6 jours de mesure avant elle : le site doit l'expliquer. | auto, manuel |
| **IMP-20** | Ajouter ou remplacer une mesure recalcule les scores des jours suivants. Ceux d'avant ne changent pas. | auto, manuel |
| **IMP-21** | Si la charge d'entraînement du sportif dépend de son score du matin, les charges concernées sont recalculées aussi. | auto |
| **IMP-22** | Une mesure ancienne, enregistrée sans intervalles RR, garde son score. | auto |
| **IMP-23** | L'import réussit en entier ou ne change rien. | non testée |
| **IMP-24** | Deux imports du même sportif passent l'un après l'autre. | auto |

## Refus

Le site choisit son message d'après le code, jamais d'après le texte de l'API.

| Situation | Statut | Code | Règle |
|---|---|---|---|
| Fonctionnalité fermée | 403 | `feature_disabled` | IMP-01 |
| Compte non approuvé | 403 | `account_pending`, `account_rejected`, `account_suspended` | IMP-01 |
| Accord manquant ou retiré | 403 | `consent_required` | IMP-02 |
| Fichier trop gros | 413 | `file_too_large` | IMP-05 |
| Format inconnu ou non accepté | 422 | `unsupported_format` | IMP-04 |
| Fichier vide ou abîmé | 422 | `unreadable_file` | IMP-04 |
| Aucun intervalle RR | 422 | `no_rr_intervals` | IMP-04 |
| Trop de lignes ou de battements | 422 | `recording_too_long` | IMP-06, IMP-14 |
| Trop court | 422 | `recording_too_short` | IMP-14 |
| Signal inexploitable | 422 | `unusable_signal` | IMP-15 |
| Date à venir | 422 | `future_date` | IMP-13 |
| Jour déjà pris | 409 | `measurement_exists` | IMP-16 |

## Hors périmètre

- Test orthostatique, fichiers Garmin et HRV4Training : prévus dans la version 0.4.0.
- Consulter et supprimer une mesure : prévu dans la version 0.4.0.
- Séances d'entraînement : version 0.6.0.
- Apple Santé : reporté.
