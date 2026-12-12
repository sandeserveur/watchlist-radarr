# watchlist-radarr

Synchronise une watchlist Letterboxd vers Radarr, sans rien redemander.

Alternative légère à Lettarrboxd : un seul fichier Python, aucune dépendance.

## Pourquoi

Les outils classiques relisent la page de chaque film et renvoient toute la watchlist à Radarr à chaque passage. Radarr répond alors « déjà ajouté » des milliers de fois par jour.

Ce script garde deux choses en mémoire :
- la correspondance film Letterboxd → identifiant TMDB : chaque page film n'est lue qu'une seule fois ;
- les films déjà demandés : il compare avec la liste de Radarr avant d'envoyer quoi que ce soit, et n'ajoute que les nouveaux.

Un film supprimé de Radarr n'est jamais redemandé, même s'il reste dans la watchlist.

Pour une watchlist de ~450 films, un passage ordinaire fait une vingtaine de requêtes et dure ~20 s. Le premier passage, lui, lit toutes les pages film à raison d'une par seconde.

## Installation

Python 3.9 ou plus récent, sans aucun paquet à installer.

```bash
git clone https://github.com/sandevistan14/watchlist-radarr.git
cd watchlist-radarr
cp .env.example .env
```

Remplis ensuite le `.env` :

| Variable | Rôle |
|---|---|
| `LETTERBOXD_USER` | Pseudo Letterboxd (la watchlist doit être publique) |
| `RADARR_URL`, `RADARR_API_KEY` | Adresse de Radarr et clé API (Réglages → Général) |
| `RADARR_QUALITY_PROFILE` | Nom exact du profil de qualité |
| `RADARR_TAG` | Tag ajouté aux films (facultatif, doit déjà exister) |
| `RADARR_ROOT_FOLDER` | Dossier racine (par défaut, le premier de Radarr) |
| `RADARR_MINIMUM_AVAILABILITY` | `announced`, `inCinemas` ou `released` |
| `RADARR_SEARCH_ON_ADD` | Lancer la recherche à l'ajout (`true`/`false`) |
| `STATE_FILE` | Fichier mémoire (par défaut `data/etat.json`) |
| `LOG_FILE` | Journal des ajouts (facultatif) |
| `LETTERBOXD_DELAY` | Pause entre deux pages Letterboxd, en secondes |

## Utilisation

```bash
python3 watchlist_radarr.py --essai
python3 watchlist_radarr.py
```

`--essai` remplit la mémoire et affiche ce qui serait ajouté, sans rien envoyer à Radarr.

Exemple de tâche cron, toutes les heures :

```cron
20 * * * * flock -n /tmp/watchlist_radarr.lock python3 /chemin/watchlist_radarr.py > /dev/null
```

Les séries présentes dans la watchlist (sans fiche TMDB film) sont ignorées.

## Licence

MIT
