# ═══════════════════════════════════════════════════════════
#  GET /api/sync — « y a-t-il du neuf ? » (temps réel par polling léger)
# ═══════════════════════════════════════════════════════════
from django.conf import settings
from rest_framework import permissions
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import UserRateThrottle

from .temps_reel import versions, ws_actif


class SyncThrottle(UserRateThrottle):
    # Le rythme « rapide » de l'app est d'une requête toutes les 3 s (20/min) :
    # large marge, mais coupe un client qui boucle.
    rate = '90/min'


@api_view(['GET'])
@permission_classes([permissions.IsAuthenticated])
@throttle_classes([SyncThrottle])
def sync(request):
    """Versions par domaine (commandes, messages, missions, pool). L'app ne
    recharge que ce qui a changé. `ws` indique si le WebSocket est disponible
    (sinon l'app reste en polling)."""
    return Response({
        'versions': versions(request.user),
        'ws': ws_actif(),
        'ws_chemin': '/ws/sync/' if ws_actif() else None,
    })
