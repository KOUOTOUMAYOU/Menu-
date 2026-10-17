"""Zone du client : ce que l'accueil, la page Plats et le fil de publications
montrent (la recherche, elle, porte sur tous les restaurants).

Trois niveaux, dans cet ordre d'affichage — jamais un autre pays :
  0. PROCHE : restaurants à moins de RAYON_KM du client (position connue) ;
  1. VILLE  : le reste de sa ville ;
  2. PAYS   : les autres villes de son pays.

Comment le client est situé :
  · position (adresse de livraison choisie ou GPS, envoyée en ?lat=&lon=) :
    sa ville et son pays sont ceux de la majorité des restaurants à moins de
    RAYON_KM (les adresses n'enregistrent ni ville ni pays) ;
  · sinon ?ville= / ?pays= envoyés par l'app, puis la ville et le pays du profil ;
  · pays toujours inconnu : celui du restaurant le plus proche.
Zone inconnue (ni position, ni ville, ni pays) : l'app prévient le client et
montre les plus populaires. Aucun restaurant dans son pays : zone « vide »,
l'app prévient et montre les plus proches, pour ne jamais afficher une page vide.
"""
from collections import Counter
from dataclasses import dataclass, field
from typing import Optional

from core.models_bannieres import normaliser_ville
from core.utils import geo

RAYON_KM = 15.0
PROCHE, VILLE, PAYS = 0, 1, 2


def _coord(valeur):
    try:
        v = float(valeur)
    except (TypeError, ValueError):
        return None
    return v if -180 <= v <= 180 else None


def _pays_du_resto(r):
    from core.paiements.routeur import pays_code_de
    return pays_code_de(r.pays)


@dataclass
class Zone:
    lat: Optional[float] = None
    lon: Optional[float] = None
    ville: str = ''                 # normalisée
    pays: str = ''                  # code ISO
    niveaux: dict = field(default_factory=dict)    # restaurant_id → PROCHE / VILLE / PAYS (pays du client)
    distances: dict = field(default_factory=dict)  # restaurant_id → km (position connue)

    @property
    def ids(self):
        """Restaurants montrés : ceux du pays du client."""
        return set(self.niveaux)

    @property
    def position(self):
        return self.lat is not None and self.lon is not None

    @property
    def connue(self):
        return self.position or bool(self.ville) or bool(self.pays)

    @property
    def vide(self):
        return self.connue and not self.niveaux

    def contient(self, restaurant_id):
        return restaurant_id in self.niveaux

    def niveau(self, restaurant_id):
        """0 proche · 1 ville · 2 pays · 3 hors du pays (jamais montré hors recherche)."""
        return self.niveaux.get(restaurant_id, 3)

    def distance(self, restaurant_id):
        return self.distances.get(restaurant_id)


def zone_de_la_requete(request, restaurants=None):
    """Zone du client d'après ?lat=&lon=&ville=&pays= et son profil.
    `restaurants` : restaurants candidats (par défaut, ouverts et vérifiés)."""
    from core.models import RestaurantProfile
    lat, lon = _coord(request.GET.get('lat')), _coord(request.GET.get('lon'))
    if lat is None or lon is None:
        lat = lon = None
    user = request.user if getattr(request.user, 'is_authenticated', False) else None
    ville = (request.GET.get('ville') or '').strip()
    pays = (request.GET.get('pays') or '').strip()
    if user:
        if not ville and lat is None:
            ville = (getattr(user, 'ville', '') or '').strip()  # position inconnue : ville du profil
        if not pays:
            pays = (getattr(user, 'pays_code', '') or getattr(user, 'pays', '') or '').strip()
    if restaurants is None:
        restaurants = RestaurantProfile.objects.filter(is_open=True, is_verified=True).only(
            'id', 'ville', 'pays', 'latitude', 'longitude')
    return calculer_zone(list(restaurants), lat, lon, ville, pays)


def calculer_zone(restaurants, lat=None, lon=None, ville='', pays=''):
    from core.paiements.routeur import pays_code_de
    zone = Zone(lat=lat, lon=lon, ville=normaliser_ville(ville), pays=pays_code_de(pays) if pays else '')
    pays_resto = {r.id: _pays_du_resto(r) for r in restaurants}
    proches = set()
    if zone.position:
        for r in restaurants:
            if r.latitude is None or r.longitude is None:
                continue
            d = geo.calculer_distance(lat, lon, r.latitude, r.longitude)
            zone.distances[r.id] = d
            if d <= RAYON_KM:
                proches.add(r.id)
        autour = [r for r in restaurants if r.id in proches]
        # La position fait foi : un client en déplacement est situé là où il est
        villes = Counter(normaliser_ville(r.ville) for r in autour if r.ville)
        if villes:
            zone.ville = villes.most_common(1)[0][0]
        pays = Counter(pays_resto[r.id] for r in autour)
        if pays:
            zone.pays = pays.most_common(1)[0][0]
        elif not zone.pays and zone.distances:
            zone.pays = pays_resto[min(zone.distances, key=zone.distances.get)]
    if not zone.pays and zone.ville:
        # Ville connue sans pays : celui des restaurants de cette ville
        pays = Counter(pays_resto[r.id] for r in restaurants if normaliser_ville(r.ville) == zone.ville)
        if pays:
            zone.pays = pays.most_common(1)[0][0]
    if not zone.pays:
        return zone
    for r in restaurants:
        if pays_resto[r.id] != zone.pays:
            continue  # jamais un autre pays
        if r.id in proches:
            zone.niveaux[r.id] = PROCHE
        elif zone.ville and normaliser_ville(r.ville) == zone.ville:
            zone.niveaux[r.id] = VILLE
        else:
            zone.niveaux[r.id] = PAYS
    return zone
