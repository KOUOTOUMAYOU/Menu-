# ═══════════════════════════════════════════════════════════
#  Vues API dédiées à l'application mobile client
# ═══════════════════════════════════════════════════════════

from rest_framework import status, permissions
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from .temps_reel import messages_lus

from datetime import timedelta

from django.db.models import Avg, Count, Max, Q, Sum
from django.utils import timezone

from .models import (
    RestaurantProfile, Plat, Categorie, Commande, Favori, Abonnement, Avis,
    PlatNote, Conversation, Message, AdresseLivraison, Banniere,
)
from .classement_plats import annoter_popularite, classer_plats
from .prechargement_plats import precharger_plats, precharger_restaurants
from .zone_client import zone_de_la_requete
from .serializers import (
    RestaurantProfileSerializer, PlatSerializer, CategorieSerializer,
    FavoriSerializer, AbonnementSerializer, AvisSerializer,
    ConversationSerializer, MessageSerializer, AdresseLivraisonSerializer,
    BanniereSerializer,
)
from . import recommendation
from .utils import geo


def _parse_coord(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ─── RESTAURANTS ─────────────────────────────────────────────
@api_view(['GET'])
@permission_classes([permissions.AllowAny])
def restaurants_list(request):
    """Tous les restaurants (la recherche de l'app porte sur tous), classés par
    niveau — moins de 15 km, même ville, même pays — et marqués `dans_zone`
    (même pays, voir core/zone_client.py) : l'accueil et la page Plats
    n'affichent qu'eux."""
    qs = RestaurantProfile.objects.filter(
        is_open=True, is_verified=True,
    ).prefetch_related('paliers_livraison').order_by('-id')
    q = request.GET.get('q', '').strip()
    if q:
        qs = qs.filter(nom__icontains=q)
    restos = list(qs)
    zone = zone_de_la_requete(request)
    # 15 km, puis ville, puis pays (les plus proches d'abord dans chaque niveau), puis ailleurs
    restos.sort(key=lambda r: (zone.niveau(r.id), zone.distance(r.id) is None, zone.distance(r.id) or 0))
    restos = precharger_restaurants(restos, user=request.user)
    data = RestaurantProfileSerializer(restos, many=True, context={'request': request}).data
    return Response(_marquer_zone(data, zone, lambda d: d['id']))


def _marquer_zone(donnees, zone, restaurant_id):
    """Ajoute `dans_zone` à chaque élément sérialisé."""
    for d in donnees:
        d['dans_zone'] = zone.contient(restaurant_id(d))
    return donnees


@api_view(['GET'])
@permission_classes([permissions.AllowAny])
def restaurant_detail(request, id):
    try:
        r = RestaurantProfile.objects.get(id=id)
    except RestaurantProfile.DoesNotExist:
        return Response({'error': 'Restaurant introuvable'}, status=status.HTTP_404_NOT_FOUND)
    data = RestaurantProfileSerializer(r, context={'request': request}).data
    plats = precharger_plats(
        Plat.objects.filter(restaurant=r, is_available=True, is_visible=True).select_related('restaurant', 'categorie'),
        user=request.user,
    )
    data['plats'] = PlatSerializer(plats, many=True, context={'request': request}).data
    return Response(data)


# ─── PLATS ───────────────────────────────────────────────────
@api_view(['GET'])
@permission_classes([permissions.AllowAny])
def plats_list(request):
    qs = Plat.objects.filter(is_available=True, is_visible=True).select_related('restaurant', 'categorie')
    restaurant = request.GET.get('restaurant')
    categorie = request.GET.get('categorie')
    popular = request.GET.get('popular')
    q = request.GET.get('q', '').strip()
    if restaurant:
        qs = qs.filter(restaurant_id=restaurant)
    if categorie:
        # Identifiant (page catégorie de l'app) ou nom (anciens clients)
        qs = qs.filter(categorie_id=categorie) if categorie.isdigit() else qs.filter(categorie__nom__iexact=categorie)
    if popular in ('1', 'true', 'True'):
        qs = qs.filter(is_popular=True)
    if q:
        qs = qs.filter(nom__icontains=q)

    # Ordre « découverte » personnalisé (ville, popularité, aléa, nouveautés) ;
    # ?ordre=recent garde l'ancien ordre chronologique.
    user = request.user if request.user.is_authenticated else None
    # Zone du client : ses plats passent devant et sont marqués `dans_zone`
    # (l'app n'affiche qu'eux hors recherche — voir core/zone_client.py)
    zone = zone_de_la_requete(request)
    if request.GET.get('ordre') == 'recent':
        plats = annoter_popularite(qs).order_by('-id')
    else:
        ville = (getattr(user, 'ville', '') or request.GET.get('ville', '')).strip()
        plats = classer_plats(annoter_popularite(qs), user=user, ville=ville, zone=zone)
    plats = precharger_plats(plats, user=user)  # ~10 requêtes au lieu de ~7 par plat
    data = PlatSerializer(plats, many=True, context={'request': request}).data
    return Response(_marquer_zone(data, zone, lambda d: d['restaurant']))


@api_view(['GET'])
@permission_classes([permissions.AllowAny])
def plat_detail(request, id):
    try:
        p = Plat.objects.select_related('restaurant', 'categorie').get(id=id)
    except Plat.DoesNotExist:
        return Response({'error': 'Plat introuvable'}, status=status.HTTP_404_NOT_FOUND)
    return Response(PlatSerializer(p, context={'request': request}).data)


# ─── CATÉGORIES ──────────────────────────────────────────────
@api_view(['GET'])
@permission_classes([permissions.AllowAny])
def categories_list(request):
    """Catégories actives, dans l'ordre choisi par l'admin."""
    qs = Categorie.objects.filter(is_active=True).annotate(
        nb_plats=Count('plat', filter=Q(plat__is_available=True, plat__is_visible=True), distinct=True),
    ).order_by('ordre', 'id')
    return Response(CategorieSerializer(qs, many=True, context={'request': request}).data)


# ─── BANNIÈRES (carrousel promo accueil) ────────────────────
# La liste complète est coûteuse à télécharger (images) : l'app ne la
# recharge que si /bannieres/version indique un changement (cf.
# AppContext.checkBannieres côté client, requête légère à chaque accueil).
@api_view(['GET'])
@permission_classes([permissions.AllowAny])
def bannieres_list(request):
    bannieres = _bannieres_ciblees(request)
    return Response(BanniereSerializer(bannieres, many=True, context={'request': request}).data)


@api_view(['GET'])
@permission_classes([permissions.AllowAny])
def bannieres_version(request):
    # Calculée sur la liste ciblée : si le client change de ville ou de zone,
    # la version change aussi et l'app recharge la bonne liste.
    bannieres = _bannieres_ciblees(request)
    dates = [b.updated_at for b in bannieres] + [z.updated_at for b in bannieres for z in b._zones]
    dernier = max(dates).isoformat() if dates else '0'
    ids = ','.join(str(b.id) for b in bannieres)
    return Response({'version': f"{len(bannieres)}:{dernier}:{ids}"})


def _float_ou_none(valeur):
    try:
        return float(valeur)
    except (TypeError, ValueError):
        return None


def _bannieres_ciblees(request):
    """Bannières actives visibles pour ce client. Paramètres (tous facultatifs) :
    pays (code ISO), ville, lat, lon. À défaut, pays/ville du compte connecté."""
    params = request.query_params
    user = request.user if request.user.is_authenticated else None
    pays = (params.get('pays') or getattr(user, 'pays_code', '') or '').strip().upper()
    ville = (params.get('ville') or getattr(user, 'ville', '') or '').strip()
    lat, lon = _float_ou_none(params.get('lat')), _float_ou_none(params.get('lon'))

    qs = (Banniere.objects.filter(is_active=True)
          .select_related('plat').prefetch_related('cible_zones').order_by('ordre', 'id'))
    resultat = []
    for b in qs:
        b._zones = list(b.cible_zones.all())
        if b.correspond(pays, ville, lat, lon, zones=b._zones):
            resultat.append(b)
    return resultat


# ─── FAVORIS ─────────────────────────────────────────────────
@api_view(['GET', 'POST'])
@permission_classes([permissions.IsAuthenticated])
def favoris(request):
    if request.method == 'GET':
        if request.GET.get('champs') == 'ids':
            # Mode léger (démarrage de l'app) : seuls les identifiants servent
            return Response(list(Favori.objects.filter(client=request.user).values('id', 'plat')))
        favs = list(Favori.objects.filter(client=request.user).select_related('plat'))
        precharger_plats([f.plat for f in favs], user=request.user)
        return Response(FavoriSerializer(favs, many=True, context={'request': request}).data)

    plat_id = request.data.get('plat')
    if not plat_id:
        return Response({'error': 'plat requis'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        plat = Plat.objects.get(id=plat_id)
    except Plat.DoesNotExist:
        return Response({'error': 'Plat introuvable'}, status=status.HTTP_404_NOT_FOUND)

    fav = Favori.objects.filter(client=request.user, plat=plat).first()
    if fav:
        fav.delete()
        liked = False
    else:
        Favori.objects.create(client=request.user, plat=plat)
        liked = True
    ids = list(Favori.objects.filter(client=request.user).values_list('plat_id', flat=True))
    return Response({'liked': liked, 'plat': plat.id, 'favoris': ids})


# ─── ABONNEMENTS ─────────────────────────────────────────────
@api_view(['GET', 'POST'])
@permission_classes([permissions.IsAuthenticated])
def abonnements(request):
    if request.method == 'GET':
        if request.GET.get('champs') == 'ids':
            return Response(list(Abonnement.objects.filter(client=request.user).values('id', 'restaurant')))
        abos = list(Abonnement.objects.filter(client=request.user).select_related('restaurant'))
        precharger_restaurants([a.restaurant for a in abos], user=request.user)
        return Response(AbonnementSerializer(abos, many=True, context={'request': request}).data)

    resto_id = request.data.get('restaurant')
    if not resto_id:
        return Response({'error': 'restaurant requis'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        resto = RestaurantProfile.objects.get(id=resto_id)
    except RestaurantProfile.DoesNotExist:
        return Response({'error': 'Restaurant introuvable'}, status=status.HTTP_404_NOT_FOUND)

    ab = Abonnement.objects.filter(client=request.user, restaurant=resto).first()
    if ab:
        ab.delete()
        following = False
    else:
        Abonnement.objects.create(client=request.user, restaurant=resto)
        following = True
    ids = list(Abonnement.objects.filter(client=request.user).values_list('restaurant_id', flat=True))
    return Response({'following': following, 'restaurant': resto.id, 'abonnements': ids})


# ─── ADRESSES DE LIVRAISON ENREGISTRÉES ──────────────────────
def _to_coord(v):
    try:
        return round(float(v), 6)
    except (TypeError, ValueError):
        return None


@api_view(['GET', 'POST'])
@permission_classes([permissions.IsAuthenticated])
def adresses(request):
    """GET : mes lieux enregistrés. POST : enregistrer un nouveau lieu (GPS)."""
    if request.method == 'GET':
        qs = AdresseLivraison.objects.filter(client=request.user)
        return Response(AdresseLivraisonSerializer(qs, many=True).data)

    lat = _to_coord(request.data.get('latitude'))
    lon = _to_coord(request.data.get('longitude'))
    adresse = (request.data.get('adresse') or '').strip()
    if lat is None or lon is None or not adresse:
        return Response({'error': 'Adresse et coordonnées GPS requises.'}, status=status.HTTP_400_BAD_REQUEST)

    is_default = str(request.data.get('is_default', '')).lower() in ('1', 'true', 'on')
    # Première adresse du client → défaut d'office
    if not AdresseLivraison.objects.filter(client=request.user).exists():
        is_default = True
    if is_default:
        AdresseLivraison.objects.filter(client=request.user).update(is_default=False)

    adr = AdresseLivraison.objects.create(
        client=request.user, label=(request.data.get('label') or '').strip(),
        adresse=adresse, details=(request.data.get('details') or '').strip(),
        latitude=lat, longitude=lon, is_default=is_default,
    )
    return Response(AdresseLivraisonSerializer(adr).data, status=status.HTTP_201_CREATED)


@api_view(['DELETE', 'PATCH'])
@permission_classes([permissions.IsAuthenticated])
def adresse_detail(request, id):
    """DELETE : supprimer. PATCH : définir comme adresse par défaut."""
    try:
        adr = AdresseLivraison.objects.get(id=id, client=request.user)
    except AdresseLivraison.DoesNotExist:
        return Response({'error': 'Adresse introuvable'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'DELETE':
        adr.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    AdresseLivraison.objects.filter(client=request.user).update(is_default=False)
    adr.is_default = True
    adr.save(update_fields=['is_default'])
    return Response(AdresseLivraisonSerializer(adr).data)


# ─── NOTATION D'UN PLAT ──────────────────────────────────────
@api_view(['POST'])
@permission_classes([permissions.IsAuthenticated])
def noter_plat(request, id):
    """POST {note: 1..5} — crée ou met à jour la note du client pour ce plat."""
    try:
        plat = Plat.objects.get(id=id)
    except Plat.DoesNotExist:
        return Response({'error': 'Plat introuvable'}, status=status.HTTP_404_NOT_FOUND)

    try:
        note = int(request.data.get('note'))
    except (TypeError, ValueError):
        return Response({'error': 'note invalide'}, status=status.HTTP_400_BAD_REQUEST)
    note = max(1, min(5, note))

    PlatNote.objects.update_or_create(
        client=request.user, plat=plat, defaults={'note': note},
    )
    avg = plat.notes.aggregate(a=Avg('note'))['a'] or note
    return Response({
        'ma_note': note,
        'note': round(avg, 1),
        'nombre_notes': plat.notes.count(),
    })


# ─── MESSAGERIE CLIENT ↔ RESTAURANT ──────────────────────────
WELCOME_TEXT = "Bonjour ! Merci de votre intérêt pour « {plat} ». Comment pouvons-nous vous aider ?"


@api_view(['GET', 'POST'])
@permission_classes([permissions.IsAuthenticated])
def conversations(request):
    """GET : mes conversations. POST {plat} : ouvre (ou retrouve) la discussion sur ce plat."""
    if request.method == 'GET':
        convs = list(
            Conversation.objects.filter(client=request.user).select_related('plat', 'restaurant')
            .annotate(
                _dernier_id=Max('messages__id'),
                _non_lus=Count('messages', filter=Q(messages__sender='restaurant', messages__is_read=False)),
            )
        )
        # Derniers messages : 1 requête pour toutes les conversations
        derniers = Message.objects.in_bulk([c._dernier_id for c in convs if c._dernier_id])
        for c in convs:
            c._dernier = derniers.get(c._dernier_id)
        precharger_plats([c.plat for c in convs], user=request.user)
        return Response(ConversationSerializer(convs, many=True, context={'request': request}).data)

    plat_id = request.data.get('plat')
    try:
        plat = Plat.objects.select_related('restaurant').get(id=plat_id)
    except (Plat.DoesNotExist, ValueError, TypeError):
        return Response({'error': 'Plat introuvable'}, status=status.HTTP_404_NOT_FOUND)

    conv, created = Conversation.objects.get_or_create(
        client=request.user, plat=plat,
        defaults={'restaurant': plat.restaurant},
    )
    if created:
        Message.objects.create(
            conversation=conv, sender='restaurant',
            texte=WELCOME_TEXT.format(plat=plat.nom),
        )
    return Response(
        ConversationSerializer(conv, context={'request': request}).data,
        status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
    )


@api_view(['GET', 'POST'])
@permission_classes([permissions.IsAuthenticated])
def conversation_messages(request, id):
    """GET : messages (marque les réponses resto comme lues). POST {texte} : envoie."""
    try:
        conv = Conversation.objects.get(id=id, client=request.user)
    except Conversation.DoesNotExist:
        return Response({'error': 'Conversation introuvable'}, status=status.HTTP_404_NOT_FOUND)

    if request.method == 'GET':
        if conv.messages.filter(sender='restaurant', is_read=False).update(is_read=True):
            messages_lus(conv)  # accusés de lecture → temps réel (seulement si changement)
        return Response(MessageSerializer(conv.messages.all(), many=True).data)

    texte = (request.data.get('texte') or '').strip()
    image = request.FILES.get('image')
    if not texte and not image:
        return Response({'error': 'Message vide'}, status=status.HTTP_400_BAD_REQUEST)
    msg = Message.objects.create(conversation=conv, sender='client', texte=texte, image=image)
    conv.save(update_fields=['updated_at'])
    return Response(MessageSerializer(msg).data, status=status.HTTP_201_CREATED)


# ─── RECOMMANDATIONS PERSONNALISÉES ──────────────────────────
@api_view(['GET'])
@permission_classes([permissions.AllowAny])
def recommandations(request):
    """
    GET /api/client/recommandations?lat=&lon=&limit=
    Plats et restaurants classés par pertinence : proximité d'abord,
    puis commandes, likes, fraîcheur et notoriété du restaurant.
    Sans lat/lon, le classement retombe sur la popularité seule.
    """
    lat = _parse_coord(request.GET.get('lat'))
    lon = _parse_coord(request.GET.get('lon'))
    try:
        limit = min(50, max(1, int(request.GET.get('limit', 20))))
    except ValueError:
        limit = 20

    # Pays du client uniquement, par niveau (15 km, ville, pays) ; zone vide
    # ou inconnue : les plus proches / populaires de partout, signalés à l'app.
    zone = zone_de_la_requete(request)
    ids_zone = zone.ids if zone.connue and not zone.vide else None
    niveau = zone.niveau if ids_zone is not None else None

    plats_payload = []
    lignes = recommendation.recommander_plats(lat, lon, limit=limit, restaurant_ids=ids_zone, niveau=niveau)
    # Préchargement groupé : l'ordre du moteur « Pour vous » est conservé tel quel
    precharger_plats([row[0] for row in lignes], user=request.user)
    for plat, score, dist, detail in lignes:
        data = PlatSerializer(plat, context={'request': request}).data
        data['score'] = score
        data['distance_km'] = dist
        data['temps_estime'] = (
            geo.estimer_temps_livraison(dist, plat.restaurant.temps_livraison_moyen)
            if dist is not None else None
        )
        data['score_detail'] = detail
        plats_payload.append(data)

    restos_payload = []
    restos_classes = recommendation.recommander_restaurants(lat, lon, limit=limit, restaurant_ids=ids_zone, niveau=niveau)
    precharger_restaurants([row[0] for row in restos_classes], user=request.user)
    for resto, score, dist in restos_classes:
        data = RestaurantProfileSerializer(resto, context={'request': request}).data
        data['score'] = score
        data['distance_km'] = dist
        data['temps_estime'] = (
            geo.estimer_temps_livraison(dist, resto.temps_livraison_moyen)
            if dist is not None else None
        )
        restos_payload.append(data)

    return Response({
        'position_utilisee': lat is not None and lon is not None,
        # 'inconnue' (ni position ni ville), 'vide' (aucun restaurant dans la zone) ou 'ok'
        'zone': 'inconnue' if not zone.connue else ('vide' if zone.vide else 'ok'),
        'plats': plats_payload,
        'restaurants': restos_payload,
    })


# ─── AVIS ────────────────────────────────────────────────────
@api_view(['POST'])
@permission_classes([permissions.IsAuthenticated])
def create_avis(request, commande_id):
    try:
        commande = Commande.objects.get(id=commande_id, client=request.user)
    except Commande.DoesNotExist:
        return Response({'error': 'Commande introuvable'}, status=status.HTTP_404_NOT_FOUND)
    if hasattr(commande, 'avis'):
        return Response({'error': 'Avis déjà déposé'}, status=status.HTTP_400_BAD_REQUEST)

    note = int(request.data.get('note', 5))
    avis = Avis.objects.create(
        commande=commande,
        client=request.user,
        restaurant=commande.restaurant,
        note=max(1, min(5, note)),
        commentaire=request.data.get('commentaire', ''),
    )
    return Response(AvisSerializer(avis).data, status=status.HTTP_201_CREATED)


# ─── Tendances (pour l'écran Notifications / découverte) ─────────────────────
@api_view(['GET'])
@permission_classes([permissions.AllowAny])
def tendances(request):
    """
    GET /api/client/tendances?jours=7
    Renvoie les plats les plus commandés sur la période (7 jours par défaut),
    les plats les plus aimés, et des recommandations personnalisées.
    """
    try:
        jours = max(1, min(90, int(request.GET.get('jours', 7))))
    except (TypeError, ValueError):
        jours = 7
    depuis = timezone.now() - timedelta(days=jours)
    base = Plat.objects.filter(is_available=True, is_visible=True).select_related('restaurant', 'categorie')
    ctx = {'request': request}

    # Les plus commandés sur la période (uniquement les commandes payées).
    top_commandes = (
        base.filter(
            lignecommande__commande__created_at__gte=depuis,
            lignecommande__commande__paiement_confirme=True,
        )
        .annotate(volume=Sum('lignecommande__quantite'))
        .filter(volume__gt=0)
        .order_by('-volume')[:10]
    )

    # Les plus aimés (tous temps confondus).
    top_likes = (
        base.annotate(nb_likes=Count('favoris', distinct=True))
        .filter(nb_likes__gt=0)
        .order_by('-nb_likes')[:10]
    )

    # Recommandations : proximité + popularité (réutilise le moteur existant).
    lat = _parse_coord(request.GET.get('lat'))
    lon = _parse_coord(request.GET.get('lon'))
    try:
        # recommander_plats renvoie des tuples (plat, score, distance, detail)
        reco_plats = [row[0] for row in recommendation.recommander_plats(lat, lon, limit=10)]
    except Exception:
        reco_plats = []

    return Response({
        'periode_jours': jours,
        'top_commandes': PlatSerializer(precharger_plats(top_commandes, request.user), many=True, context=ctx).data,
        'top_likes': PlatSerializer(precharger_plats(top_likes, request.user), many=True, context=ctx).data,
        'recommandations': PlatSerializer(precharger_plats(reco_plats, request.user), many=True, context=ctx).data,
    })
