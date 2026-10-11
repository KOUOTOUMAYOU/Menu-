# ═══════════════════════════════════════════════════════════
#  API mobile — bannières horaires (moments de repas)
# ═══════════════════════════════════════════════════════════

from datetime import timedelta

from django.db.models import F, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import permissions, serializers, status
from rest_framework.decorators import api_view, permission_classes, throttle_classes
from rest_framework.response import Response
from rest_framework.throttling import AnonRateThrottle, UserRateThrottle

from .models_moments import BanniereMoment, MomentRepas, StatBanniereMoment


class MomentRepasSerializer(serializers.ModelSerializer):
    class Meta:
        model = MomentRepas
        fields = ['id', 'nom', 'icone']


class BanniereMomentSerializer(serializers.ModelSerializer):
    moments = MomentRepasSerializer(many=True, read_only=True)
    heure_debut = serializers.TimeField(format='%H:%M')
    heure_fin = serializers.TimeField(format='%H:%M')

    class Meta:
        model = BanniereMoment
        fields = [
            'id', 'moments', 'badge', 'titre', 'sous_titre', 'texte_couleur', 'icone',
            'bouton_texte', 'bouton_fond_couleur', 'bouton_texte_couleur',
            'fond_type', 'fond_image', 'fond_couleur', 'fond_degrade_debut', 'fond_degrade_fin', 'voile_opacite',
            'animation', 'anim_couleur_1', 'anim_couleur_2', 'anim_vitesse', 'anim_intensite', 'anim_position',
            'heure_debut', 'heure_fin', 'jours', 'date_debut', 'date_fin', 'updated_at',
        ]


def _float(valeur):
    try:
        return float(valeur)
    except (TypeError, ValueError):
        return None


@api_view(['GET'])
@permission_classes([permissions.AllowAny])
def bannieres_moments(request):
    """Bannières candidates pour ce client (ciblage + période). L'app choisit
    elle-même celles de l'instant, à l'heure locale du téléphone, et bascule
    seule d'une plage à l'autre sans recharger."""
    p = request.query_params
    user = request.user if request.user.is_authenticated else None
    pays = (p.get('pays') or getattr(user, 'pays_code', '') or '').strip().upper()
    ville = (p.get('ville') or getattr(user, 'ville', '') or '').strip()
    lat, lon = _float(p.get('lat')), _float(p.get('lon'))

    # Marge d'un jour : le fuseau du téléphone peut différer de celui du serveur
    aujourdhui = timezone.localdate()
    qs = (BanniereMoment.objects.filter(is_active=True, moments__is_active=True)
          .filter(Q(date_fin__isnull=True) | Q(date_fin__gte=aujourdhui - timedelta(days=1)))
          .filter(Q(date_debut__isnull=True) | Q(date_debut__lte=aujourdhui + timedelta(days=1)))
          .distinct()
          .prefetch_related('cible_zones', 'moments')
          .order_by('ordre', 'id'))
    retenues = [b for b in qs if b.correspond(pays, ville, lat, lon, zones=list(b.cible_zones.all()))]
    return Response(BanniereMomentSerializer(retenues, many=True, context={'request': request}).data)


class StatThrottle(UserRateThrottle):
    rate = '120/min'


class StatAnonThrottle(AnonRateThrottle):
    rate = '60/min'


@api_view(['POST'])
@permission_classes([permissions.AllowAny])
@throttle_classes([StatThrottle, StatAnonThrottle])
def banniere_moment_stat(request, pk):
    """Compte un affichage ou un clic (statistiques admin)."""
    champ = {'affichage': 'affichages', 'clic': 'clics'}.get(request.data.get('type'))
    if not champ:
        return Response({'error': 'type invalide'}, status=status.HTTP_400_BAD_REQUEST)
    banniere = get_object_or_404(BanniereMoment, pk=pk)
    stat, _ = StatBanniereMoment.objects.get_or_create(banniere=banniere, jour=timezone.localdate())
    StatBanniereMoment.objects.filter(pk=stat.pk).update(**{champ: F(champ) + 1})
    return Response({'ok': True})
