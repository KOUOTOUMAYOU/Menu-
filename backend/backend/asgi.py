"""
ASGI : HTTP Django + WebSocket de synchronisation temps réel.

Utilisé seulement par un serveur ASGI (Daphne/Uvicorn) sur VPS ou conteneur.
Sur un hébergement mutualisé (Passenger/WSGI), c'est wsgi.py qui sert l'app et
le temps réel passe par /api/sync (polling léger) — voir core/temps_reel.py.
"""

import os

from django.core.asgi import get_asgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'backend.settings')

django_asgi = get_asgi_application()

from channels.routing import ProtocolTypeRouter, URLRouter  # noqa: E402
from channels.security.websocket import AllowedHostsOriginValidator  # noqa: E402
from django.urls import path  # noqa: E402

from core.consumers import SyncConsumer  # noqa: E402

application = ProtocolTypeRouter({
    'http': django_asgi,
    'websocket': AllowedHostsOriginValidator(URLRouter([
        path('ws/sync/', SyncConsumer.as_asgi()),
    ])),
})
