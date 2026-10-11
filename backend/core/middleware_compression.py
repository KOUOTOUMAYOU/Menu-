"""Compression gzip des réponses JSON de l'API.

Le catalogue de plats pèse ~125 Ko en JSON brut (~15 Ko compressé) : sur les
réseaux mobiles, c'est le premier facteur de lenteur ressenti à l'ouverture de
l'app. L'app (fetch natif iOS/Android) envoie Accept-Encoding: gzip et
décompresse d'elle-même.

Limité volontairement à /api/ : les pages HTML (admin, espaces web) portent
des jetons CSRF, et compresser un secret avec du contenu influencé par
l'attaquant expose à BREACH. L'API, authentifiée par en-tête JWT, n'a pas ce
problème.
"""
from django.middleware.gzip import GZipMiddleware


class GZipApiMiddleware(GZipMiddleware):
    def process_response(self, request, response):
        if not request.path.startswith('/api/'):
            return response
        if not response.get('Content-Type', '').startswith('application/json'):
            return response
        return super().process_response(request, response)
