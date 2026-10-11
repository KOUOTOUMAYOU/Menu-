"""Temps réel : versions de synchronisation, /api/sync et WebSocket."""
from asgiref.sync import async_to_sync
from channels.testing import WebsocketCommunicator
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from .models import Commande, Conversation, Livraison, Message, Plat, RestaurantProfile, User
from .tests import NO_THROTTLE
from .temps_reel import versions


def scenario():
    client = User.objects.create_user(username='c@tr.cm', email='c@tr.cm', password='x', role='client')
    ru = User.objects.create_user(username='r@tr.cm', email='r@tr.cm', password='x', role='restaurant')
    livreur = User.objects.create_user(username='l@tr.cm', email='l@tr.cm', password='x', role='livreur')
    resto = RestaurantProfile.objects.create(user=ru, nom='R', adresse='x', ville='Douala', is_open=True,
                                             is_verified=True, commission_rate=10)
    plat = Plat.objects.create(restaurant=resto, nom='P', prix=1000)
    return client, ru, livreur, resto, plat


@override_settings(REST_FRAMEWORK=NO_THROTTLE)
class VersionsTests(TestCase):
    def test_commande_livraison_message_incrementent_les_bons_acteurs(self):
        client, ru, livreur, resto, plat = scenario()
        with self.captureOnCommitCallbacks(execute=True):
            cmd = Commande.objects.create(client=client, restaurant=resto, montant_total=1000)
        self.assertEqual(versions(client)['commandes'], 1)
        self.assertEqual(versions(ru)['commandes'], 1)

        with self.captureOnCommitCallbacks(execute=True):
            liv = Livraison.objects.create(commande=cmd, livreur=livreur, statut='assignee')
        self.assertEqual(versions(livreur)['missions'], 1)
        self.assertEqual(versions(client)['commandes'], 2)

        # Position GPS : la carte du client bouge, pas la liste des missions
        liv.latitude_actuelle, liv.longitude_actuelle = 4.05, 9.7
        with self.captureOnCommitCallbacks(execute=True):
            liv.save(update_fields=['latitude_actuelle', 'longitude_actuelle'])
        self.assertEqual(versions(client)['commandes'], 3)
        self.assertEqual(versions(livreur)['missions'], 1)

        conv = Conversation.objects.create(client=client, restaurant=resto, plat=plat)
        with self.captureOnCommitCallbacks(execute=True):
            Message.objects.create(conversation=conv, sender='restaurant', texte='Bonjour')
        self.assertEqual((versions(client)['messages'], versions(ru)['messages']), (1, 1))

    def test_endpoint_sync_et_accuses_de_lecture_sans_boucle(self):
        client, ru, _, resto, plat = scenario()
        api = APIClient()
        api.force_authenticate(client)
        self.assertEqual(APIClient().get('/api/sync').status_code, 401)
        data = api.get('/api/sync').json()
        self.assertEqual(data['versions'], {'commandes': 0, 'messages': 0, 'missions': 0})
        self.assertFalse(data['ws'])

        conv = Conversation.objects.create(client=client, restaurant=resto, plat=plat)
        with self.captureOnCommitCallbacks(execute=True):
            Message.objects.create(conversation=conv, sender='restaurant', texte='Coucou')
        with self.captureOnCommitCallbacks(execute=True):
            api.get(f'/api/client/conversations/{conv.pk}/messages')  # marque lu → +1
        v = api.get('/api/sync').json()['versions']['messages']
        with self.captureOnCommitCallbacks(execute=True):
            api.get(f'/api/client/conversations/{conv.pk}/messages')  # rien de nouveau → pas de +1
        self.assertEqual(api.get('/api/sync').json()['versions']['messages'], v)

    def test_livreur_voit_la_version_du_pool(self):
        _, _, livreur, _, _ = scenario()
        api = APIClient()
        api.force_authenticate(livreur)
        self.assertIn('pool', api.get('/api/sync').json()['versions'])


@override_settings(REALTIME_WS=True, CHANNEL_LAYERS={'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}})
class WebSocketTests(TransactionTestCase):
    def test_evenement_pousse_au_client_connecte(self):
        from backend.asgi import application
        client, _, _, resto, _ = scenario()

        async def deroule():
            refuse = WebsocketCommunicator(application, '/ws/sync/?token=faux', headers=[(b'origin', b'http://localhost')])
            ok, _ = await refuse.connect()
            assert not ok
            ws = WebsocketCommunicator(application, f'/ws/sync/?token={AccessToken.for_user(client)}',
                                       headers=[(b'origin', b'http://localhost')])
            ok, _ = await ws.connect()
            assert ok
            from channels.db import database_sync_to_async
            await database_sync_to_async(Commande.objects.create)(client=client, restaurant=resto, montant_total=500)
            msg = await ws.receive_json_from(timeout=3)
            await ws.disconnect()
            return msg

        self.assertEqual(async_to_sync(deroule)(), {'type': 'sync', 'domaine': 'commandes'})
