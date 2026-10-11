"""WebSocket de synchronisation (actif seulement si REALTIME_WS=1).

ws(s)://<hôte>/ws/sync/?token=<JWT d'accès>
Le serveur pousse {"domaine": "commandes" | "messages" | "missions" | "pool"}
à chaque changement ; l'app recharge alors ce domaine. Sans WebSocket
(hébergement mutualisé), l'app retombe sur /api/sync.
"""
from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer


@database_sync_to_async
def _utilisateur(token):
    from django.contrib.auth import get_user_model
    from rest_framework_simplejwt.tokens import AccessToken
    try:
        uid = AccessToken(token)['user_id']
        return get_user_model().objects.filter(pk=uid, is_active=True).first()
    except Exception:
        return None


class SyncConsumer(AsyncJsonWebsocketConsumer):
    async def connect(self):
        token = (parse_qs(self.scope.get('query_string', b'').decode()).get('token') or [''])[0]
        self.user = await _utilisateur(token)
        if self.user is None:
            await self.close(code=4401)
            return
        self.groupes = [f'user_{self.user.pk}']
        if getattr(self.user, 'role', '') == 'livreur':
            self.groupes.append('livreurs')
        for g in self.groupes:
            await self.channel_layer.group_add(g, self.channel_name)
        await self.accept()

    async def disconnect(self, code):
        for g in getattr(self, 'groupes', []):
            await self.channel_layer.group_discard(g, self.channel_name)

    async def receive_json(self, content, **kwargs):
        if content.get('type') == 'ping':  # maintien de connexion côté app
            await self.send_json({'type': 'pong'})

    async def sync_evenement(self, event):
        await self.send_json({'type': 'sync', 'domaine': event['domaine']})
