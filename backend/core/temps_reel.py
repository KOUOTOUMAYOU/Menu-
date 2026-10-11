"""Temps réel hybride : versions en base (polling léger) + WebSocket optionnel.

signaler(users, domaine) :
  1. incrémente la VersionSync de chaque utilisateur (polling /api/sync) ;
  2. si REALTIME_WS est activé, pousse aussi l'événement sur le WebSocket
     (groupe « user_<id> ») pour une mise à jour instantanée.
Le tout APRÈS commit de la transaction : un client prévenu trop tôt
relirait l'ancien état.

Les signaux Django (bas de fichier) appellent signaler() quand une commande,
une livraison ou un message change.
"""
import logging

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import F
from django.db.models.signals import post_save
from django.dispatch import receiver

from .models_temps_reel import VersionSync

log = logging.getLogger(__name__)

POOL = 'pool'  # domaine global (user NULL)


def ws_actif():
    return bool(getattr(settings, 'REALTIME_WS', False))


def _incrementer(user_id, domaine):
    n = VersionSync.objects.filter(user_id=user_id, domaine=domaine).update(version=F('version') + 1)
    if not n:
        try:
            with transaction.atomic():
                VersionSync.objects.create(user_id=user_id, domaine=domaine, version=1)
        except IntegrityError:  # créée entre-temps par une requête concurrente
            VersionSync.objects.filter(user_id=user_id, domaine=domaine).update(version=F('version') + 1)


def _pousser_ws(groupes, domaine):
    try:
        from asgiref.sync import async_to_sync
        from channels.layers import get_channel_layer
        couche = get_channel_layer()
        if couche is None:
            return
        for g in groupes:
            async_to_sync(couche.group_send)(g, {'type': 'sync.evenement', 'domaine': domaine})
    except Exception:  # le temps réel ne doit jamais casser une écriture métier
        log.exception('Envoi WebSocket impossible')


def signaler(user_ids, domaine):
    """Prévient ces utilisateurs (ids, None ignorés) qu'un domaine a changé."""
    ids = {u for u in user_ids if u}

    def appliquer():
        for uid in ids:
            _incrementer(uid, domaine)
        if ws_actif():
            _pousser_ws([f'user_{u}' for u in ids], domaine)

    if ids:
        transaction.on_commit(appliquer)


def signaler_pool():
    """Le pool des missions libres a changé (commun à tous les livreurs)."""
    def appliquer():
        _incrementer(None, POOL)
        if ws_actif():
            _pousser_ws(['livreurs'], POOL)
    transaction.on_commit(appliquer)


def versions(user):
    """{domaine: version} de cet utilisateur, + versions globales utiles."""
    domaines_globaux = [POOL] if getattr(user, 'role', '') == 'livreur' else []
    lignes = VersionSync.objects.filter(user=user).values_list('domaine', 'version')
    resultat = {d: 0 for d, _ in VersionSync.DOMAINES if d != POOL}
    resultat.update(dict(lignes))
    if domaines_globaux:
        resultat.update(dict(VersionSync.objects.filter(user__isnull=True, domaine__in=domaines_globaux)
                             .values_list('domaine', 'version')))
        resultat.setdefault(POOL, 0)
    return resultat


# ─── Qui prévenir quand quoi change ──────────────────────────
def _acteurs_commande(commande):
    restaurant = getattr(commande, 'restaurant', None)
    livraison = getattr(commande, 'livraison', None) if hasattr(commande, 'livraison') else None
    return [commande.client_id, getattr(restaurant, 'user_id', None), getattr(livraison, 'livreur_id', None)]


@receiver(post_save, sender='core.Commande')
def commande_modifiee(sender, instance, **kwargs):
    signaler(_acteurs_commande(instance), 'commandes')
    # Commande proposée au pool des livreurs indépendants (ou retirée)
    if getattr(instance, 'livraison_libre', False):
        signaler_pool()


@receiver(post_save, sender='core.Livraison')
def livraison_modifiee(sender, instance, created=False, update_fields=None, **kwargs):
    commande = instance.commande
    if commande is None:
        return
    restaurant = getattr(commande, 'restaurant', None)
    signaler([commande.client_id, getattr(restaurant, 'user_id', None), instance.livreur_id], 'commandes')
    # Simple mise à jour de position : seule la carte du client est concernée
    if update_fields and set(update_fields) <= {'latitude_actuelle', 'longitude_actuelle'}:
        return
    signaler([instance.livreur_id], 'missions')
    if created:
        signaler_pool()  # la commande quitte le pool


@receiver(post_save, sender='core.Message')
def message_cree(sender, instance, created=False, **kwargs):
    conv = instance.conversation
    signaler([conv.client_id, getattr(conv.restaurant, 'user_id', None)], 'messages')


def messages_lus(conversation):
    """Accusés de lecture (mise à jour en masse, sans signal post_save)."""
    signaler([conversation.client_id, getattr(conversation.restaurant, 'user_id', None)], 'messages')
