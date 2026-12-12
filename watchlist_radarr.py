import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent


def charger_env(fichier):
    if not fichier.exists():
        return
    for ligne in fichier.read_text().splitlines():
        ligne = ligne.strip()
        if ligne and not ligne.startswith("#") and "=" in ligne:
            cle, valeur = ligne.split("=", 1)
            os.environ.setdefault(cle.strip(), valeur.strip().strip('"').strip("'"))


charger_env(DOSSIER / ".env")


def env(nom, defaut=None):
    valeur = os.environ.get(nom, defaut)
    if valeur is None or valeur == "":
        sys.exit(f"variable {nom} manquante (voir .env.example)")
    return valeur


UTILISATEUR = env("LETTERBOXD_USER")
WATCHLIST = f"https://letterboxd.com/{UTILISATEUR}/watchlist/"
RADARR = env("RADARR_URL").rstrip("/")
CLE = env("RADARR_API_KEY")
PROFIL = env("RADARR_QUALITY_PROFILE")
TAG = os.environ.get("RADARR_TAG", "")
RACINE = os.environ.get("RADARR_ROOT_FOLDER", "")
DISPONIBILITE = os.environ.get("RADARR_MINIMUM_AVAILABILITY", "released")
RECHERCHE = os.environ.get("RADARR_SEARCH_ON_ADD", "true").lower() == "true"
ETAT = Path(os.environ.get("STATE_FILE", DOSSIER / "data" / "etat.json"))
LOG = Path(os.environ["LOG_FILE"]) if os.environ.get("LOG_FILE") else None
PAUSE = float(os.environ.get("LETTERBOXD_DELAY", "1"))
UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36"}
ESSAI = "--essai" in sys.argv


def log(msg):
    ligne = f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    print(ligne, flush=True)
    if LOG:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a") as f:
            f.write(ligne + "\n")


def page(url):
    req = urllib.request.Request(url, headers=UA)
    return urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")


def radarr(chemin, donnees=None):
    req = urllib.request.Request(RADARR + chemin, headers={"X-Api-Key": CLE, "Content-Type": "application/json"},
                                 data=json.dumps(donnees).encode() if donnees is not None else None,
                                 method="POST" if donnees is not None else "GET")
    return json.loads(urllib.request.urlopen(req, timeout=60).read() or "null")


def films_watchlist():
    slugs, url = [], WATCHLIST
    while url:
        html = page(url)
        slugs += re.findall(r'data-target-link="(/film/[^"]+/)"', html)
        suivant = re.search(r'class="next"[^>]*href="([^"]+)"|href="([^"]+)"[^>]*class="next"', html)
        url = "https://letterboxd.com" + (suivant.group(1) or suivant.group(2)) if suivant else None
        if url:
            time.sleep(PAUSE)
    return list(dict.fromkeys(slugs))


def tmdb_du_film(slug):
    html = page("https://letterboxd.com" + slug)
    m = re.search(r'href="[^"]*themoviedb\.org/movie/(\d+)', html)
    nom = re.search(r'<meta property="og:title" content="([^"]+)"', html)
    return (int(m.group(1)) if m else None), (nom.group(1) if nom else slug)


def main():
    etat = json.loads(ETAT.read_text()) if ETAT.exists() else {"films": {}, "demandes": []}
    demandes = set(etat["demandes"])
    slugs = films_watchlist()
    if not slugs:
        raise RuntimeError("watchlist vide ou page Letterboxd illisible")
    nouveaux = [s for s in slugs if s not in etat["films"]]
    for s in nouveaux:
        tmdb, nom = tmdb_du_film(s)
        etat["films"][s] = {"tmdb": tmdb, "nom": nom}
        time.sleep(PAUSE)
    dans_radarr = {m["tmdbId"] for m in radarr("/api/v3/movie")}
    a_ajouter = []
    for s in slugs:
        f = etat["films"][s]
        if not f["tmdb"]:
            continue
        if f["tmdb"] in dans_radarr:
            demandes.add(f["tmdb"])
        elif f["tmdb"] not in demandes:
            a_ajouter.append(f)
    ajoutes = 0
    if a_ajouter and not ESSAI:
        profil = next(p["id"] for p in radarr("/api/v3/qualityprofile") if p["name"] == PROFIL)
        racine = RACINE or radarr("/api/v3/rootfolder")[0]["path"]
        tags = [t["id"] for t in radarr("/api/v3/tag") if TAG and t["label"] == TAG]
        for f in a_ajouter:
            try:
                radarr("/api/v3/movie", {"title": f["nom"], "tmdbId": f["tmdb"], "qualityProfileId": profil,
                                         "rootFolderPath": racine, "minimumAvailability": DISPONIBILITE,
                                         "monitored": True, "tags": tags, "addOptions": {"searchForMovie": RECHERCHE}})
                ajoutes += 1
                log(f"ajouté : {f['nom']} (TMDB {f['tmdb']})")
            except urllib.error.HTTPError as e:
                if e.code != 400:
                    log(f"échec {f['nom']} : HTTP {e.code}")
                    continue
            demandes.add(f["tmdb"])
    etat["demandes"] = sorted(demandes) if not ESSAI else etat["demandes"]
    ETAT.parent.mkdir(parents=True, exist_ok=True)
    ETAT.write_text(json.dumps(etat, ensure_ascii=False))
    series = sum(1 for s in slugs if not etat["films"][s]["tmdb"])
    log(f"{len(slugs)} films dans la watchlist, {len(nouveaux)} pages film lues, {series} sans TMDB (séries), "
        f"{len(a_ajouter)} à ajouter{' (essai, rien envoyé)' if ESSAI else ''}, {ajoutes} ajoutés")


if __name__ == "__main__":
    main()
