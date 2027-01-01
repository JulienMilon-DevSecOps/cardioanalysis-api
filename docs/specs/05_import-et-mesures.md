# 05 — Import et mesures

> Version : 0.4.0, complétée en 0.4.1 (IMP-06) et en 0.5.0 (export, IMP-56 à IMP-60). Tests manuels : [05](../tests-manuels/05_import-et-mesures.md),
> et [06](../tests-manuels/06_forme.md) pour l'export.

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
7. Plus tard, il retrouve ses mesures dans une liste, en ouvre une, ou la supprime.
8. Dans le détail d'une mesure, il voit ses graphiques : intervalles RR et fréquence cardiaque au fil du temps, spectre, nuage de Poincaré.

## Règles

### Accès

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-01** | Il faut un compte approuvé et la fonctionnalité du format ouverte pour ce compte : `import.polar` pour les textes et les CSV (Polar, Elite HRV, Garmin), `import.garmin_fit` pour les fichiers `.fit`. Le format est reconnu avant toute lecture du fichier. | auto, manuel |
| **IMP-02** | L'import exige les trois accords obligatoires ([ACC-08](02_accords-et-donnees.md#accords)). L'aperçu ne les exige pas, car il n'enregistre rien. | auto, manuel |
| **IMP-03** | Une mesure est toujours enregistrée pour l'utilisateur connecté, jamais pour un autre. | auto |

### Fichier

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-04** | Trois formats sont acceptés : un texte avec un intervalle RR par ligne, un CSV avec une colonne RR, et un fichier `.fit` (Garmin et applications d'entraînement). Le format est reconnu d'après le contenu, pas d'après l'extension. | auto, manuel |
| **IMP-05** | La taille maximale est de 10 Mo par défaut. Au-delà, la réception s'arrête sans lire la suite. | auto, manuel |
| **IMP-06** | Un fichier de plus de 10 000 lignes ou de 10 000 battements est refusé, soit environ 2 h 30 au repos, quel que soit son format. Pour un `.fit`, les battements sont comptés pendant la lecture, avant toute analyse (type, phases, qualité). Une séance n'est pas concernée (IMP-64). | auto, manuel |
| **IMP-07** | Le fichier n'est jamais conservé, même après une erreur. Son nom n'est ni enregistré, ni journalisé, ni renvoyé. | auto, manuel |

### Fichiers Garmin (.fit)

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-49** | Un fichier `.fit` est accepté s'il contient les intervalles RR, que la montre n'enregistre qu'avec l'option VFC activée. Il se traite ensuite comme les autres formats : au repos ou test orthostatique. | auto, manuel |
| **IMP-50** | Une activité avec un sport (course, vélo, natation…) est une **séance**. L'aperçu la reconnaît, même si cardiolab ne connaît pas ce sport. Elle s'enregistre comme une séance (IMP-61), jamais comme une mesure. Une activité sans sport précis (« autre », respiration) est jugée sur ses battements. | auto, manuel |
| **IMP-51** | Un `.fit` sans intervalles RR, qui n'est pas une séance, est refusé avec son propre code, pour que le site explique le réglage de la montre. | auto, manuel |
| **IMP-52** | La date proposée est celle du début de l'activité, en temps universel. Le sportif la confirme. | auto, manuel |
| **IMP-53** | Un `.fit` est limité à 1 Mo, car sa lecture est lente : environ 5 secondes par Mo. Une mesure de 30 minutes en fait moins de 100 Ko. Les fichiers `.fit` sont lus un à la fois : une demande attend au plus 10 secondes, puis l'API répond « occupé » avec le délai à respecter, et le site réessaie. | auto, manuel |
| **IMP-54** | Un `.fit` abîmé, tronqué ou d'un type inattendu est refusé avec un code, jamais avec une erreur du serveur. | auto, manuel |
| **IMP-55** | La fonctionnalité `import.garmin_csv` est supprimée : un CSV Garmin a une colonne RR et relève de `import.polar`. | auto, manuel |

### Séances (.fit)

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-61** | Une séance s'importe avec son propre envoi. Il faut les accords obligatoires et deux fonctionnalités ouvertes : `import.garmin_fit` et `training.sessions`. | auto |
| **IMP-62** | L'aperçu donne l'heure de début (temps universel), le sport, la durée et la fréquence cardiaque moyenne. Le sportif peut corriger le sport, la durée et la fréquence, ajouter son effort et des notes. Le **jour** est envoyé par le site, car le fichier ne connaît pas l'heure locale. | auto |
| **IMP-63** | La durée est celle du chrono de la montre, **sans les pauses**. Sans chrono utilisable, elle va du premier au dernier point du fichier. La fréquence moyenne tient compte du temps que dure chaque point, comme la montre. Une fréquence impossible (hors de 30 à 250) est ignorée. Une durée nulle ou de plus de 24 h est refusée, sauf si le sportif envoie la bonne. | auto |
| **IMP-64** | Les battements d'une séance ne sont pas utilisés : leur nombre n'est pas limité. La taille du fichier le reste (IMP-53), soit environ 6 h de séance. | auto |
| **IMP-65** | Un même fichier ne s'importe **qu'une fois**, reconnu à son heure de début, même si la séance a changé de jour. Une fois la séance supprimée, il peut l'être à nouveau. | auto |
| **IMP-66** | Si une séance sans heure de début, donc saisie à la main, existe le même jour pour le même sport, l'import demande une confirmation. La durée n'est pas comparée : elle ne serait jamais exactement la même. | auto |
| **IMP-67** | Le fichier n'est pas conservé, ni sa courbe. La fréquence la plus haute tenue 5 secondes est gardée, pour la future fréquence maximale observée. | auto |

### Aperçu

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-08** | L'aperçu n'enregistre rien. | manuel |
| **IMP-09** | Il propose un type : au repos, orthostatique, séance ou inconnu. C'est une suggestion : le sportif décide. | auto, manuel |
| **IMP-10** | Si le fichier ne contient pas de date, la date est vide. Le site la demande, sans proposer celle du jour comme si elle venait du fichier. | auto, manuel |
| **IMP-11** | La qualité est évaluée après correction des battements anormaux, comme à l'import. | auto |

### Import

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-12** | Deux types de mesure peuvent être importés : au repos et test orthostatique. Le type est celui que le sportif a confirmé, jamais un autre. | auto, manuel |
| **IMP-13** | La date va du 1er janvier 2000 à aujourd'hui. « Aujourd'hui » tient compte du fuseau horaire le plus avancé, pour ne bloquer personne. | auto, manuel |
| **IMP-14** | Une mesure au repos dure au moins 1 minute, battements impossibles retirés. Les deux types comptent au plus 2 000 battements, soit environ 30 minutes. | auto, manuel |
| **IMP-15** | Le signal doit être un rythme cardiaque exploitable. Un signal parfaitement plat est refusé. | auto, manuel |
| **IMP-16** | Il y a une seule mesure par jour et par type : une mesure au repos et un test orthostatique peuvent avoir la même date. Si le jour est déjà pris pour ce type, l'import est refusé, l'ancienne mesure est montrée et rien ne change. | auto, manuel |
| **IMP-17** | L'ancienne mesure est remplacée seulement si la demande le confirme. Confirmer alors que le jour est libre crée simplement la mesure. | auto, manuel |
| **IMP-18** | Les résultats et les intervalles RR sont enregistrés. | auto, manuel |

### Test orthostatique

Le sportif reste allongé environ 5 minutes, se lève, puis reste debout environ 5 minutes, sans
arrêter l'enregistrement.

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-25** | Le test est un seul enregistrement continu. Le moment du lever est trouvé automatiquement : la fréquence cardiaque monte d'au moins 10 bpm et reste élevée. | auto, manuel |
| **IMP-26** | Les phases allongée et debout durent chacune au moins 4 minutes. Si le lever n'est pas trouvé ou si une phase est trop courte, le test est refusé et rien n'est enregistré. | auto, manuel |
| **IMP-27** | Le résultat donne deux scores de 0 à 100 : le **score de forme**, comme pour une mesure au repos, et le **score de réponse au lever**, qui ne dépend d'aucun autre jour. | auto, manuel |
| **IMP-28** | Le score de forme compare la phase allongée à celles des tests précédents, jamais aux mesures au repos. | auto, manuel |
| **IMP-29** | Le résultat montre aussi la hausse de fréquence cardiaque au lever. Pour les phases allongée et debout : durée, fréquence cardiaque, variabilité (RMSSD) et qualité. Pour le lever, trop court pour la variabilité : durée et fréquence maximale. | auto, manuel |
| **IMP-30** | La hausse de fréquence cardiaque au lever est située par rapport à des repères : **faible** sous 5 bpm, **habituelle** de 5 à 30 bpm, **élevée** au-dessus de 30 bpm. Les limites sont renvoyées avec le résultat, pour que le site les affiche. | auto, manuel |
| **IMP-31** | Un repère n'est pas un diagnostic : aucun nom de maladie ni mot comme « anormal » n'est renvoyé. Le site explique chaque repère et précise qu'un test isolé ne permet pas de conclure. | auto, manuel |
| **IMP-32** | La variabilité n'a pas de repère général, car elle diffère trop d'une personne à l'autre : le score de forme la compare aux tests précédents du sportif. | auto |

### Score de forme

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-19** | Le score va de 0 à 100 et compare la mesure à celles du même type des jours précédents. Il reste à 50 tant qu'il y a moins de 6 jours de mesure avant elle : le site doit l'expliquer. | auto, manuel |
| **IMP-20** | Ajouter ou remplacer une mesure recalcule les scores de forme des jours suivants, pour le même type de mesure. Ceux d'avant ne changent pas. | auto, manuel |
| **IMP-21** | Si la charge d'entraînement du sportif dépend du score de forme de sa mesure principale, les charges concernées sont recalculées aussi. | auto |
| **IMP-22** | Une mesure ancienne, enregistrée sans intervalles RR, garde son score. | auto |
| **IMP-23** | L'import réussit en entier ou ne change rien. | auto |
| **IMP-24** | Deux imports du même sportif passent l'un après l'autre. | auto |

### Consulter et supprimer

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-33** | Il faut un compte approuvé. Aucun accord ni aucune fonctionnalité n'est demandé : retrouver et supprimer ses données reste possible quand l'import est fermé. | auto |
| **IMP-34** | Une mesure est désignée par son type et sa date. Celle d'un autre utilisateur est introuvable, exactement comme une mesure qui n'existe pas. | auto |
| **IMP-35** | La liste montre les mesures au repos et les tests orthostatiques, la plus récente d'abord. Elle se filtre par type et par période, et indique le nombre total de mesures trouvées. | auto, manuel |
| **IMP-36** | La liste est découpée en pages de 30 mesures par défaut, 100 au plus. | auto |
| **IMP-37** | Chaque mesure de la liste a le même résumé qu'à l'import. | auto |
| **IMP-38** | Le détail ajoute toutes les valeurs calculées : variabilité, spectre, nuage de Poincaré, complexité. Pour un test orthostatique, celles des phases allongée et debout, et les variations entre les deux. Chaque valeur a son unité. | auto, manuel |
| **IMP-39** | Supprimer une mesure efface aussi ses intervalles RR. La suppression est définitive : le site demande confirmation avant. | auto, manuel |
| **IMP-40** | Après une suppression, les scores de forme des jours suivants sont recalculés, pour le même type de mesure. La charge d'entraînement du jour, si elle dépendait de ce score, est effacée, comme le fait cardiolab : elle attend une nouvelle mesure. | auto |
| **IMP-41** | Supprimer une mesure qui n'existe plus répond qu'elle est introuvable et ne change rien. | auto, manuel |

### Exporter

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-56** | Les mesures se téléchargent en CSV, **un fichier par type de mesure** : les deux types n'ont pas les mêmes valeurs. Les droits sont ceux de la liste (IMP-33). | auto, manuel |
| **IMP-57** | Il y a une ligne par mesure, de la plus ancienne à la plus récente, avec toutes les valeurs du détail (IMP-38), arrondies à 4 décimales. Une valeur absente donne une cellule vide. La période est facultative ; sans mesure, il ne reste que les titres. | auto, manuel |
| **IMP-58** | Le fichier s'ouvre directement dans un **tableur en français** : point-virgule entre les cellules, virgule décimale, UTF-8 avec marque d'ordre des octets, dates `AAAA-MM-JJ`. Les titres sont des codes fixes, avec leur unité. | auto, manuel |
| **IMP-59** | Aucune cellule n'est lue comme une **formule** : il n'y a pas de texte libre, et un texte qui commencerait par `=`, `+`, `-`, `@`, une tabulation ou un retour chariot est précédé d'une apostrophe. | auto, manuel |
| **IMP-60** | Le nom du fichier ne contient que le type de mesure, aucun identifiant. Les intervalles RR n'y sont pas : ils relèvent de l'export des données personnelles (version 0.7.0). | auto, manuel |

### Graphiques d'une mesure

| Règle | Description | Vérifiée par |
|---|---|---|
| **IMP-42** | Les graphiques sont calculés à la demande à partir des intervalles RR enregistrés : rien de plus n'est gardé en base. Les droits sont ceux du détail (IMP-33, IMP-34). | auto |
| **IMP-43** | Quatre séries : les intervalles RR et la fréquence cardiaque au fil du temps, le spectre de puissance, le nuage de Poincaré. Chaque point porte ses valeurs exactes, que le site affiche au survol, et chaque série donne ses unités. | auto, manuel |
| **IMP-44** | Les séries sont celles de l'analyse : artefacts corrigés et valeurs impossibles retirées, comme cardiolab le fait. Les valeurs du détail s'y retrouvent : les puissances VLF, LF et HF sont les aires du spectre, SD1 et SD2 ceux du nuage. Les battements corrigés sont signalés par leur temps, pour que le site les distingue. | auto, manuel |
| **IMP-45** | Les séries dans le temps couvrent toute la mesure, du premier au dernier battement. Pour un test orthostatique, elles donnent les limites des phases allongée, de transition et debout. | auto, manuel |
| **IMP-46** | Le spectre s'arrête à 0,4 Hz, la fin des hautes fréquences. Il donne les limites des bandes VLF, LF et HF et la puissance de chacune. | auto |
| **IMP-47** | Pour un test orthostatique, le spectre et le nuage portent sur une phase : allongée par défaut, ou debout. La transition, trop courte, n'en a pas. Une phase ne se demande que là : pour une mesure au repos, ou pour les séries dans le temps, elle est refusée. | auto, manuel |
| **IMP-48** | Une mesure sans intervalles RR enregistrés, venue d'un ancien import, a son détail mais pas de graphiques. | auto |

## Refus

Le site choisit son message d'après le code, jamais d'après le texte de l'API.

| Situation | Statut | Code | Règle |
|---|---|---|---|
| Fonctionnalité fermée | 403 | `feature_disabled` | IMP-01 |
| Compte non approuvé | 403 | `account_pending`, `account_rejected`, `account_suspended` | IMP-01 |
| Accord manquant ou retiré | 403 | `consent_required` | IMP-02 |
| Fichier trop gros | 413 | `file_too_large` | IMP-05, IMP-53 |
| Format inconnu ou non accepté | 422 | `unsupported_format` | IMP-04 |
| Fichier vide ou abîmé | 422 | `unreadable_file` | IMP-04 |
| Aucun intervalle RR | 422 | `no_rr_intervals` | IMP-04, IMP-51 |
| Séance envoyée comme une mesure | 422 | `workout_not_supported` | IMP-50 |
| Séance d'un fichier déjà importé ; `workout` la donne | 409 | `workout_already_imported` | IMP-65 |
| Séance déjà saisie à la main, à confirmer ; `workout` la donne | 409 | `workout_exists` | IMP-66 |
| Profil sportif absent, pour une séance | 409 | `profile_required` | ENT-13 |
| Trop de lignes ou de battements ; séance de plus de 24 h | 422 | `recording_too_long` | IMP-06, IMP-14, IMP-63 |
| Trop court, ou séance sans durée | 422 | `recording_too_short` | IMP-14, IMP-63 |
| Lecteur `.fit` occupé plus de 10 s (`Retry-After`) | 503 | `import_busy` | IMP-53 |
| Lever non trouvé, ou phase trop courte | 422 | `phases_not_detected` | IMP-25, IMP-26 |
| Signal inexploitable | 422 | `unusable_signal` | IMP-15 |
| Date à venir | 422 | `future_date` | IMP-13 |
| Jour déjà pris | 409 | `measurement_exists` | IMP-16 |
| Mesure introuvable, ou d'un autre utilisateur | 404 | `measurement_not_found` | IMP-34, IMP-41 |
| Période à l'envers (début après fin) | 422 | `invalid_period` | IMP-35, IMP-57 |
| Filtre ou page hors limites | 422 | — | IMP-35, IMP-36 |
| Mesure sans intervalles RR | 404 | `raw_data_missing` | IMP-48 |
| Phase demandée pour une mesure au repos ou une série dans le temps | 422 | `phase_not_available` | IMP-47 |
| Phases d'un test plus trouvées par la version actuelle de cardiolab | 422 | `phases_not_detected` | IMP-45 |
| Série ou phase inconnue | 422 | — | IMP-43, IMP-47 |

## Hors périmètre

- Fichiers HRV4Training : en attente. Les exports décrits ne contiennent que des indicateurs, sans intervalles RR (issue #5).
- Import de plusieurs jours en une fois : à étudier à partir d'un export qui contient les intervalles RR.
- Date locale d'une activité `.fit` : le fichier donne l'heure universelle, le sportif corrige la date si besoin.
- Test orthostatique en deux fichiers, un par position.
- Historique et comparaison des tests orthostatiques : version 0.8.0.
- Images des graphiques : l'API ne renvoie que les points. Le site en fait des graphiques interactifs, avec les valeurs au survol.
- Courbe de fréquence cardiaque d'une séance, dérive, récupération : version 0.8.0.
- Choix de la méthode du spectre : celle de l'analyse (Lomb-Scargle).
- Autres protocoles (cohérence, récupération…) : version 0.8.0.
- Heure de la mesure : la base ne garde que la date.
- Saisie et charge des séances : spec [07](07_entrainement.md).
- Apple Santé : reporté.
