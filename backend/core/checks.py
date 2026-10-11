"""Vérifications de déploiement (`python manage.py check`).

Signale les fichiers statiques du code absents du manifeste de collectstatic :
c'est la cause n°1 des pages en erreur 500 en production qui fonctionnent en
DEBUG=True (le manifeste n'y est pas utilisé). Le correctif : relancer
`python manage.py collectstatic --noinput` sur le serveur.
"""
import json
import os

from django.conf import settings
from django.core.checks import Warning, register


@register('staticfiles', deploy=False)
def statiques_absents_du_manifeste(app_configs, **kwargs):
    manifeste = os.path.join(str(settings.STATIC_ROOT), 'staticfiles.json')
    if settings.DEBUG or not os.path.exists(manifeste):
        return []
    try:
        chemins = json.load(open(manifeste, encoding='utf-8')).get('paths', {})
    except (OSError, ValueError):
        return [Warning('Manifeste des fichiers statiques illisible.', hint='Relancez collectstatic.', id='core.W001')]
    manquants = []
    for dossier in settings.STATICFILES_DIRS:
        for racine, _, fichiers in os.walk(dossier):
            for f in fichiers:
                rel = os.path.relpath(os.path.join(racine, f), dossier).replace(os.sep, '/')
                if rel not in chemins:
                    manquants.append(rel)
    if not manquants:
        return []
    return [Warning(
        f'{len(manquants)} fichier(s) statique(s) absent(s) du manifeste : {", ".join(sorted(manquants)[:15])}'
        + ('…' if len(manquants) > 15 else ''),
        hint='Lancez `python manage.py collectstatic --noinput` puis redémarrez l\'application.',
        id='core.W002',
    )]
