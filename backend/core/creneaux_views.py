"""API des créneaux de livraison côté client (voir core/creneaux.py)."""

from collections import OrderedDict

from django.utils import timezone
from rest_framework import permissions
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response

from . import creneaux
from .models import Plat


@api_view(['GET'])
@permission_classes([permissions.AllowAny])
def heures_panier(request):
    """
    GET /api/client/creneaux/?plats=12,15,40

    Pour chaque restaurant des plats demandés : peut-il livrer maintenant
    (« dès que possible »), et quelles heures peuvent être programmées dans
    les HORIZON_JOURS jours, groupées par jour local du restaurant.

    [{restaurant_id, restaurant_nom, livrable_maintenant, prochain_creneau,
      delai_minutes, jours: [{date: 'AAAA-MM-JJ', libelle, heures: [ISO…]}]}]
    """
    ids = [int(i) for i in (request.query_params.get('plats') or '').split(',') if i.strip().isdigit()]
    plats = (Plat.objects.filter(id__in=ids[:100], is_available=True, is_visible=True)
             .select_related('restaurant').prefetch_related('creneaux', 'restaurant__creneaux'))

    par_resto = OrderedDict()
    for plat in sorted(plats, key=lambda p: ids.index(p.pk)):
        par_resto.setdefault(plat.restaurant_id, (plat.restaurant, []))[1].append(plat)

    maintenant = timezone.now()
    resultat = []
    for restaurant, plats_resto in par_resto.values():
        horaire = creneaux.horaire_plats(restaurant, plats_resto)
        prochain = creneaux.prochain_creneau(restaurant, horaire, maintenant)
        local = maintenant.astimezone(creneaux.fuseau(restaurant)).date()
        jours = OrderedDict()
        for heure in creneaux.heures_proposees(restaurant, horaire, maintenant):
            jour = heure.date()
            if jour not in jours:
                ecart = (jour - local).days
                libelle = ("Aujourd'hui" if ecart == 0 else 'Demain' if ecart == 1
                           else f"{creneaux.NOMS_JOURS[jour.weekday()]} {jour.day:02d}/{jour.month:02d}")
                jours[jour] = {'date': jour.isoformat(), 'libelle': libelle, 'heures': []}
            jours[jour]['heures'].append(heure.isoformat())
        resultat.append({
            'restaurant_id': restaurant.pk,
            'restaurant_nom': restaurant.nom,
            'livrable_maintenant': restaurant.is_open and creneaux.livrable_a(restaurant, horaire, maintenant),
            'prochain_creneau': prochain.isoformat() if prochain else None,
            'delai_minutes': int(restaurant.temps_livraison_moyen or 0),
            'jours': list(jours.values()) if restaurant.is_open else [],
        })
    return Response(resultat)
