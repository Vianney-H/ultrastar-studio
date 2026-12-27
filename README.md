# UltraStar Studio

Application conteneurisée pour rechercher une chanson sur YouTube, générer les paroles et les notes au format UltraStar (via `rakuri255/UltraSinger`), suivre les créations en cours dans un dossier externe, puis les déplacer vers votre bibliothèque UltraStar depuis l'IHM web.

## Structure des volumes

- `/data/staging` : créations en cours, chacune dans un sous-dossier contenant `status.json`, `process.log` et les fichiers générés.
- `/data/library` : bibliothèque UltraStar finale (prête pour UltraStar Deluxe / UltraStar Play).

## Lancement local (dev)

```bash
cp .env.example .env
docker compose -f compose.yaml -f docker-compose.dev.yml up --build
```

Puis ouvrir `http://localhost:8080`.

## Déploiement (GHCR / Portainer)

Le workflow `.github/workflows/docker-publish.yml` publie automatiquement l'image sur `ghcr.io` à chaque push sur `main` ou tag `v*`.
Utilisez ensuite `compose.yaml` dans Portainer en renseignant `GITHUB_OWNER`, `HOST_STAGING_DIR` et `HOST_LIBRARY_DIR`.

## Évolutivité (drivers)

Le traitement est isolé derrière l'interface `SongProcessor` (`app/services/processors/base.py`) :
- `ultrasinger_local` (défaut) : exécution 100 % locale sur CPU/GPU.
- `modal_gpu` : déport serverless sur GPU T4 via **Modal.com** (`modal deploy modal_worker.py`, puis renseigner `PROCESSOR_DRIVER=modal_gpu` et `MODAL_ENDPOINT_URL`).
