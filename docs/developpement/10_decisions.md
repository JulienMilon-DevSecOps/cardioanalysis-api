# 10 — Décisions

Les choix qui ne se devinent pas en lisant le code, et leur raison.

## Comptes et sécurité

| Décision | Raison |
|---|---|
| Keycloak gère les comptes et les mots de passe | L'API ne voit jamais de mot de passe |
| Le compte est créé au premier appel, pas par Keycloak | L'API reste la seule barrière : périodes, nombre de places, validation |
| Statut et rôle lus en base à chaque requête | Une suspension s'applique tout de suite, sans attendre la fin du jeton |
| Aucune route ne donne le rôle administrateur | Il faut déjà avoir accès à la base |
| L'adresse e-mail n'est pas copiée en base | Moins de données personnelles ; elle est lue dans Keycloak au moment d'envoyer |

## Données personnelles

| Décision | Raison |
|---|---|
| Les accords sont en ajout seul, protégés par un trigger | Ils servent de preuve |
| Retirer un accord obligatoire = supprimer son compte | Le service ne peut pas fonctionner sans lui |
| Les trois accords obligatoires sont exigés par l'API | Le site ne suffit pas : on peut appeler l'API sans lui |
| Le fichier importé n'est jamais conservé | Les intervalles RR suffisent pour recalculer |
| Le questionnaire est séparé du compte et n'a aucune question de santé | Minimisation des données |
| L'export des données ne peut pas être coupé | C'est un droit |

## Fonctionnalités et e-mails

| Décision | Raison |
|---|---|
| Une nouveauté arrive à l'état `off` | L'administrateur l'essaie avant de l'ouvrir |
| `beta` et `all` donnent les mêmes droits | `beta` ajoute seulement un badge sur le site |
| Les réponses du questionnaire sont des codes stables | Le site peut changer les textes sans casser les statistiques |
| Un e-mail part après la réponse, et son échec n'annule rien | L'action compte plus que sa notification |

## Mesures

| Décision | Raison |
|---|---|
| cardiolab calcule, l'API applique les règles du produit | Un seul endroit pour la science |
| Une mesure par jour et par protocole | Le score compare des jours entre eux |
| Remplacer une mesure demande une confirmation | Éviter une perte par erreur |
| La méthode de charge est verrouillée dès la première séance | Les charges enregistrées ne seraient plus comparables |
