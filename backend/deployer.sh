#!/usr/bin/env bash
# ═══════════════════════════════════════════════════════════
#  Déploiement d'une nouvelle version (cPanel / tout serveur).
#  À lancer depuis le dossier backend/, environnement Python activé :
#      source /home/<compte>/virtualenv/<app>/3.x/bin/activate
#      bash deployer.sh
#  Oublier collectstatic provoque des pages 500 en production (DEBUG=False)
#  qui fonctionnent en DEBUG=True : ce script ne l'oublie jamais.
# ═══════════════════════════════════════════════════════════
set -euo pipefail
cd "$(dirname "$0")"

echo "▶ 1/5  Dépendances"
pip install -q -r requirements.txt

echo "▶ 2/5  Migrations de la base"
python manage.py migrate --noinput

echo "▶ 3/5  Fichiers statiques (manifeste regénéré)"
python manage.py collectstatic --noinput --clear -v 0

echo "▶ 4/5  Vérifications"
python manage.py check

echo "▶ 5/5  Redémarrage de l'application (Passenger)"
mkdir -p tmp && touch tmp/restart.txt

echo "✅ Déploiement terminé."
