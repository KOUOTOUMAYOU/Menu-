"""Zone du client : les restaurants « de sa ville » montrés à l'accueil et sur
la page Plats (la recherche, elle, porte sur tous les restaurants).

Comment la zone est déterminée :
  1. Position connue (adresse de livraison choisie ou GPS, envoyée en ?lat=&lon=) :
     restaurants à moins de RAYON_KM du client, plus toute la ville où il se
     trouve — déduite de la position : la ville la plus représentée parmi les
     restaurants de ce rayon (les adresses n'enregistrent pas de nom de ville).
     Un client en déplacement voit donc les restaurants de là où il est.
  2. Sinon, la ville du profil (ou ?ville=) : restaurants de cette ville.
  3. Ni l'un ni l'autre : zone inconnue (l'app affiche un message et les plus
     populaires).
Une zone sans aucun restaurant est « vide » : l'app prévient le client et
montre les plus proches à la place, pour ne jamais afficher une page vide.
"""
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

from core.utils import geo
from core.models_bannieres import normaliser_ville

RAYON_KM = 15.0


def _coord(valeur):
    try:
        v = float(valeur)
    except (TypeError, ValueError):
        return None
    return v if -180 <= v <= 180 else None


@dataclass
class Zone:
    lat: Optional[float] = None
    lon: Optional[float] = None
    ville: str = ''                    # normalisée
    ids: set = field(default_factory=set)   # restaurants de la zone
    distances: dict = field(default_factory=dict)  # restaurant_id → km (position connue)

    @property
    def position(self):
        return self.lat is not None and self.lon is not None

    @property
    def connue(self):
        return self.position or bool(self.ville)

    @property
    def vide(self):
        return self.connue and not self.ids

    def contient(self, restaurant_id):
        return restaurant_id in self.ids

    def distance(self, restaurant_id):
        return self.distances.get(restaurant_id)


def zone_de_la_requete(request, restaurants=None):
    """Zone du client d'après ?lat=&lon=&ville= et son profil.
    `restaurants` : restaurants candidats (par défaut, ouverts et vérifiés)."""
    from core.models import RestaurantProfile
    lat, lon = _coord(request.GET.get('lat')), _coord(request.GET.get('lon'))
    if lat is None or lon is None:
        lat = lon = None
    user = request.user if getattr(request.user, 'is_authenticated', False) else None
    ville = (request.GET.get('ville') or '').strip()
    if not ville and lat is None and user:
        ville = (getattr(user, 'ville', '') or '').strip()  # position inconnue : ville du profil
    if restaurants is None:
        restaurants = RestaurantProfile.objects.filter(is_open=True, is_verified=True).only(
            'id', 'ville', 'latitude', 'longitude')
    return calculer_zone(list(restaurants), lat, lon, ville)


def calculer_zone(restaurants, lat=None, lon=None, ville=''):
    zone = Zone(lat=lat, lon=lon, ville=normaliser_ville(ville))
    proches = set()
    if zone.position:
        for r in restaurants:
            if r.latitude is None or r.longitude is None:
                continue
            d = geo.calculer_distance(lat, lon, r.latitude, r.longitude)
            zone.distances[r.id] = d
            if d <= RAYON_KM:
                proches.add(r.id)
        if not zone.ville:
            villes = Counter(normaliser_ville(r.ville) for r in restaurants if r.id in proches and r.ville)
            if villes:
                zone.ville = villes.most_common(1)[0][0]
    zone.ids = proches | {r.id for r in restaurants if zone.ville and normaliser_ville(r.ville) == zone.ville}
    return zone
