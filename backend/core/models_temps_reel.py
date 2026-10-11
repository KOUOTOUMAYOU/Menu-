"""Versions de synchronisation (temps réel sans WebSocket).

Chaque utilisateur a un compteur par « domaine » (commandes, messages,
missions) qui augmente dès qu'un changement le concerne. L'app interroge
/api/sync — une seule requête indexée — et ne recharge que les domaines dont
la version a bougé. Fonctionne sur tout hébergement (y compris mutualisé,
multi-process) car l'état est en base, pas en mémoire.

`user = NULL` porte les versions globales (ex. pool des missions libres,
commun à tous les livreurs indépendants).
"""
from django.conf import settings
from django.db import models


class VersionSync(models.Model):
    DOMAINES = [
        ('commandes', 'Commandes'),
        ('messages', 'Messages'),
        ('missions', 'Missions du livreur'),
        ('pool', 'Missions libres (global)'),
    ]

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True,
                             related_name='versions_sync')
    domaine = models.CharField(max_length=20, choices=DOMAINES)
    version = models.PositiveBigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['user', 'domaine'], name='version_sync_unique')]
        indexes = [models.Index(fields=['user', 'domaine'])]
