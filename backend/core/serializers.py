from rest_framework import serializers
from django.contrib.auth import get_user_model
from django.db.models import Sum, Avg
from . import creneaux
from .models import (
    RestaurantProfile, Categorie, Plat, Commande, LigneCommande,
    Livraison, Avis, Favori, Abonnement, Conversation, Message, AdresseLivraison,
    RestaurantMedia, Reservation, Banniere, CommandeGroupe,
)

User = get_user_model()


class UserSerializer(serializers.ModelSerializer):
    avatar = serializers.SerializerMethodField()
    niveau = serializers.SerializerMethodField()
    solde_livreur = serializers.SerializerMethodField()
    # Faux pour un compte créé via Google/Apple : l'app adapte la suppression
    # de compte et propose de « définir » plutôt que « changer » le mot de passe.
    a_mot_de_passe = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'email', 'first_name', 'last_name', 'role',
            'telephone', 'allergies', 'pays', 'pays_code', 'ville', 'avatar', 'points_solde', 'niveau',
            'paiement_numero', 'paiement_operateur',
            'gain_total', 'nombre_livraisons', 'solde_livreur', 'a_mot_de_passe',
        ]
        # Le solde (points) et les gains ne se modifient jamais via l'API profil.
        read_only_fields = [
            'role', 'points_solde', 'gain_total', 'nombre_livraisons',
        ]

    def get_a_mot_de_passe(self, obj):
        return obj.has_usable_password()

    def get_solde_livreur(self, obj):
        return int(obj.solde_livreur) if obj.role == 'livreur' else 0

    def get_niveau(self, obj):
        from .fidelite import niveau
        return niveau(getattr(obj, 'points_solde', 0) or 0)

    def get_avatar(self, obj):
        return obj.avatar.url if obj.avatar else None


class AdresseLivraisonSerializer(serializers.ModelSerializer):
    class Meta:
        model = AdresseLivraison
        fields = ['id', 'label', 'adresse', 'details', 'latitude', 'longitude', 'is_default', 'created_at']
        read_only_fields = ['created_at']


class BanniereSerializer(serializers.ModelSerializer):
    class Meta:
        model = Banniere
        fields = [
            'id', 'badge', 'titre', 'sous_titre', 'texte_couleur',
            'plat', 'bouton_texte_couleur', 'bouton_fond_couleur',
            'fond_type', 'fond_image', 'fond_couleur', 'fond_degrade_debut', 'fond_degrade_fin',
            'image_droite',
        ]


class CategorieSerializer(serializers.ModelSerializer):
    # Nombre de plats visibles (annoté par la vue ; 0 sinon)
    nb_plats = serializers.IntegerField(read_only=True, default=0)

    class Meta:
        model = Categorie
        fields = [
            'id', 'nom', 'description', 'icone_type', 'icone', 'icone_image',
            'image_presentation', 'nb_plats',
        ]


class PalierLivraisonSerializer(serializers.Serializer):
    jusqu_a_km = serializers.DecimalField(max_digits=5, decimal_places=1)
    prix = serializers.DecimalField(max_digits=10, decimal_places=0)


class RestaurantProfileSerializer(serializers.ModelSerializer):
    note_moyenne = serializers.ReadOnlyField()
    nombre_plats = serializers.SerializerMethodField()
    nombre_abonnes = serializers.SerializerMethodField()
    is_following = serializers.SerializerMethodField()
    plat_du_jour = serializers.SerializerMethodField()
    paliers_livraison = PalierLivraisonSerializer(many=True, read_only=True)
    horaires = serializers.SerializerMethodField()

    class Meta:
        model = RestaurantProfile
        fields = [
            'id', 'nom', 'description', 'adresse', 'ville', 'latitude', 'longitude',
            'logo', 'cover_image', 'is_open', 'note_moyenne', 'temps_livraison_moyen',
            'frais_livraison', 'paliers_livraison', 'prix_reservation', 'nombre_plats',
            'nombre_abonnes', 'is_following', 'plat_du_jour',
            'reservations_actives', 'plats_a_emporter_actifs', 'livraison_active', 'devise',
            'horaires',
        ]

    def get_horaires(self, obj):
        # Créneaux de livraison (core/creneaux.py) ; préchargés par precharger_restaurants
        return creneaux.resume(obj, creneaux.horaire_restaurant(obj))

    # Les valeurs « _… » sont posées par precharger_restaurants (anti N+1) ;
    # à défaut, calcul unitaire (détail d'un restaurant).
    def get_nombre_plats(self, obj):
        if hasattr(obj, '_nb_plats'):
            return obj._nb_plats
        return obj.plats.filter(is_available=True, is_visible=True).count()

    def get_nombre_abonnes(self, obj):
        if hasattr(obj, '_nb_abonnes'):
            return obj._nb_abonnes
        return obj.abonnes.count()

    def get_is_following(self, obj):
        # Le client courant suit-il déjà ce restaurant ?
        request = self.context.get('request')
        if not request or not request.user or request.user.is_anonymous:
            return False
        if hasattr(obj, '_est_suivi'):
            return obj._est_suivi
        return obj.abonnes.filter(client=request.user).exists()

    def get_plat_du_jour(self, obj):
        if hasattr(obj, '_plat_du_jour_id'):
            return obj._plat_du_jour_id
        from django.utils import timezone
        p = obj.plats.filter(plat_du_jour_le=timezone.localdate(), is_available=True).first()
        return p.id if p else None


class PlatSerializer(serializers.ModelSerializer):
    categorie_nom = serializers.SerializerMethodField()
    type_plat_label = serializers.CharField(source='get_type_plat_display', read_only=True)
    restaurant_nom = serializers.SerializerMethodField()
    note = serializers.SerializerMethodField()
    nombre_notes = serializers.SerializerMethodField()
    ma_note = serializers.SerializerMethodField()
    nombre_commandes = serializers.SerializerMethodField()
    nombre_likes = serializers.SerializerMethodField()
    composition = serializers.SerializerMethodField()
    images = serializers.SerializerMethodField()
    flou = serializers.SerializerMethodField()
    groupes_complements = serializers.SerializerMethodField()
    elements_inclus = serializers.SerializerMethodField()
    prix_client = serializers.SerializerMethodField()
    est_favori = serializers.SerializerMethodField()
    moments = serializers.SerializerMethodField()
    horaires = serializers.SerializerMethodField()
    horaires_propres = serializers.SerializerMethodField()
    # Devise du restaurant : tous les prix du plat y sont exprimés (sans conversion)
    devise = serializers.CharField(source='restaurant.devise', read_only=True, default='XAF')

    class Meta:
        model = Plat
        fields = [
            'id', 'restaurant', 'restaurant_nom', 'categorie', 'categorie_nom',
            'type_plat', 'type_plat_label',
            'nom', 'description', 'prix', 'prix_client', 'frais_livraison', 'image', 'images', 'flou',
            'groupes_complements', 'elements_inclus', 'is_available', 'is_popular',
            'allergies', 'ingredients', 'composition', 'note', 'nombre_notes', 'ma_note',
            'nombre_commandes', 'nombre_likes', 'est_favori', 'moments', 'created_at', 'devise',
            'horaires', 'horaires_propres',
        ]
        read_only_fields = ['restaurant']

    def get_horaires(self, obj):
        # Horaire EFFECTIF : celui du restaurant, restreint par celui du plat s'il en a un
        if not obj.restaurant:
            return None
        return creneaux.resume(obj.restaurant, creneaux.horaire_plats(obj.restaurant, [obj]))

    def get_horaires_propres(self, obj):
        return bool(obj.pk and obj.creneaux.all())

    def get_moments(self, obj):
        # Moments de repas (bannières horaires) ; préchargés par precharger_plats
        return [m.pk for m in obj.moments.all()]

    def get_prix_client(self, obj):
        # Prix réellement affiché et payé par le client (base + pourcentage plateforme)
        return obj.prix_client

    def get_est_favori(self, obj):
        # Le client courant a-t-il déjà aimé ce plat ?
        request = self.context.get('request')
        if not request or not request.user or request.user.is_anonymous:
            return False
        if hasattr(obj, '_est_favori'):  # préchargé (core/prechargement_plats.py)
            return obj._est_favori
        return obj.favoris.filter(client=request.user).exists()

    def get_categorie_nom(self, obj):
        return obj.categorie.nom if obj.categorie else None

    def get_restaurant_nom(self, obj):
        return obj.restaurant.nom if obj.restaurant else None

    def get_note(self, obj):
        # Note du plat = moyenne de ses notes (étoiles) clients. 0 si pas encore noté.
        if hasattr(obj, '_note_moy'):
            return obj._note_moy
        avg = obj.notes.aggregate(a=Avg('note'))['a']
        return round(avg, 1) if avg is not None else 0

    def get_nombre_notes(self, obj):
        if hasattr(obj, '_nb_notes'):
            return obj._nb_notes
        return obj.notes.count()

    def get_ma_note(self, obj):
        request = self.context.get('request')
        if not request or not request.user or request.user.is_anonymous:
            return None
        if hasattr(obj, '_ma_note'):
            return obj._ma_note
        mine = obj.notes.filter(client=request.user).first()
        return mine.note if mine else None

    def get_images(self, obj):
        """Aperçus allégés plutôt que les originaux : c'est ce que l'app
        affiche, et cela divise le poids téléchargé par ~20."""
        urls = []
        if obj.image:
            urls.append(obj.url_affichage)
        urls.extend(p.url_affichage for p in obj.photos.all() if p.image)
        return urls

    def get_flou(self, obj):
        """Placeholder affiché pendant le chargement de la photo principale."""
        return obj.flou or ''

    def get_groupes_complements(self, obj):
        """Options à choisir (un seul choix par groupe).

        Les options indisponibles sont écartées côté serveur : l'application
        n'a ainsi jamais à connaître cette règle.
        """
        return [
            {
                'id': groupe.pk,
                'nom': groupe.nom,
                'obligatoire': groupe.obligatoire,
                'options': [
                    {
                        'id': option.pk,
                        'nom': option.nom,
                        'supplement': int(option.supplement),
                    }
                    for option in groupe.options.all() if option.disponible
                ],
            }
            for groupe in obj.groupes_complements.all()
        ]

    def get_elements_inclus(self, obj):
        """Ce qui vient avec le plat : information seule, aucun choix."""
        return [e.nom for e in obj.elements_inclus.all()]

    def get_nombre_commandes(self, obj):
        if hasattr(obj, '_nb_commandes'):  # annoté par classement_plats (évite N+1)
            return obj._nb_commandes or 0
        total = obj.lignecommande_set.aggregate(t=Sum('quantite'))['t'] if hasattr(obj, 'lignecommande_set') else None
        if total is None:
            total = LigneCommande.objects.filter(plat=obj).aggregate(t=Sum('quantite'))['t']
        return total or 0

    def get_nombre_likes(self, obj):
        if hasattr(obj, '_nb_likes'):
            return obj._nb_likes or 0
        return obj.favoris.count()

    def get_composition(self, obj):
        raw = obj.ingredients or ''
        return [p.strip() for p in raw.replace(';', ',').split(',') if p.strip()]

    def _normalize_composition_input(self, value):
        if value in (None, ''):
            return ''
        if isinstance(value, str):
            return ', '.join([p.strip() for p in value.replace(';', ',').split(',') if p.strip()])
        if isinstance(value, list):
            parts = []
            for item in value:
                if not isinstance(item, str):
                    raise serializers.ValidationError('Chaque élément de composition doit être une chaîne.')
                cleaned = item.strip()
                if cleaned:
                    parts.append(cleaned)
            return ', '.join(parts)
        raise serializers.ValidationError('La composition doit être une liste de chaînes ou une chaîne.')

    def validate(self, attrs):
        attrs = super().validate(attrs)
        if hasattr(self, 'initial_data') and 'composition' in self.initial_data:
            attrs['ingredients'] = self._normalize_composition_input(self.initial_data.get('composition'))
        return attrs


class LigneCommandeSerializer(serializers.ModelSerializer):
    plat_details = PlatSerializer(source='plat', read_only=True)

    class Meta:
        model = LigneCommande
        fields = ['id', 'plat', 'plat_details', 'quantite', 'prix_unitaire']


class CommandeSerializer(serializers.ModelSerializer):
    lignes = LigneCommandeSerializer(many=True, read_only=True)
    restaurant_details = RestaurantProfileSerializer(source='restaurant', read_only=True)
    client_details = serializers.SerializerMethodField()
    livraison_statut = serializers.SerializerMethodField()
    suivi = serializers.SerializerMethodField()
    code_retrait = serializers.SerializerMethodField()
    livraison_prevue_le = serializers.SerializerMethodField()

    class Meta:
        model = Commande
        fields = [
            'id', 'client', 'client_details', 'restaurant', 'restaurant_details',
            'statut', 'livraison_statut', 'montant_total', 'frais_livraison',
            'part_livreur', 'adresse_livraison', 'emporter', 'code_retrait',
            'notes', 'delai_estime', 'created_at', 'lignes', 'paiement_confirme',
            'suivi', 'points_utilises', 'reduction_points', 'devise', 'livraison_prevue_le',
        ]
        # Sortie uniquement : une commande n'est jamais écrite via ce
        # serializer (création dans checkout_groupe, paiement via webhook).
        # Sans ça, `paiement_confirme` / `montant_total` étaient modifiables.
        read_only_fields = fields

    def get_livraison_prevue_le(self, obj):
        return creneaux.iso_restaurant(obj)

    def get_code_retrait(self, obj):
        """Code de retrait d'une commande à emporter — visible du seul client
        propriétaire (il le présente au restaurant pour débloquer les fonds)."""
        if not obj.emporter or not obj.code_retrait:
            return None
        demandeur = getattr(self.context.get('request'), 'user', None)
        return obj.code_retrait if demandeur and demandeur.pk == obj.client_id else None

    def get_client_details(self, obj):
        """Profil client complet pour le client lui-même et son restaurant ;
        contact réduit (nom + téléphone) pour le livreur assigné ; rien sinon."""
        if not obj.client:
            return None
        demandeur = getattr(self.context.get('request'), 'user', None)
        r = obj.restaurant
        est_proprio = demandeur and (
            demandeur.pk == obj.client_id
            or (r and demandeur.pk == getattr(r, 'user_id', None))
        )
        if est_proprio:
            return UserSerializer(obj.client, context=self.context).data
        liv = getattr(obj, 'livraison', None)
        if demandeur and liv and demandeur.pk == liv.livreur_id:
            return {
                'id': obj.client.pk,
                'first_name': obj.client.first_name,
                'last_name': obj.client.last_name,
                'telephone': obj.client.telephone,
            }
        return None

    def get_livraison_statut(self, obj):
        liv = getattr(obj, 'livraison', None)
        return liv.statut if liv else None

    def get_suivi(self, obj):
        """Données de suivi cartographique en direct pour l'app cliente :
        position du livreur, lieu de livraison, point de collecte (restaurant),
        coordonnées du livreur et ETA. Renvoie None hors livraison active.

        Le bloc `client` (nom + téléphone) n'est exposé qu'au livreur assigné,
        au client lui-même ou au restaurant de la commande."""
        liv = getattr(obj, 'livraison', None)
        if not liv:
            return None

        def _pt(lat, lon):
            if lat is None or lon is None:
                return None
            return {'lat': float(lat), 'lon': float(lon)}

        livreur = liv.livreur
        r = obj.restaurant
        data = {
            'statut': liv.statut,
            'livreur': {
                'nom': (livreur.get_full_name() or livreur.username) if livreur else None,
                'telephone': getattr(livreur, 'telephone', '') if livreur else '',
                'note': float(getattr(livreur, 'note_moyenne', 0) or 0) if livreur else 0,
            } if livreur else None,
            'livreur_position': _pt(liv.latitude_actuelle, liv.longitude_actuelle),
            'destination': _pt(obj.latitude_livraison, obj.longitude_livraison),
            'restaurant_position': _pt(getattr(r, 'latitude', None), getattr(r, 'longitude', None)) if r else None,
            'code_present': bool(liv.code_confirmation),
            'eta_minutes': self._eta_minutes(obj, liv),
        }

        demandeur = getattr(self.context.get('request'), 'user', None)
        autorise = demandeur and (
            demandeur.pk == obj.client_id
            or demandeur.pk == liv.livreur_id
            or (r and demandeur.pk == getattr(r, 'user_id', None))
        )
        if autorise and obj.client:
            data['client'] = {
                'nom': obj.client.get_full_name() or obj.client.username,
                'telephone': obj.client.telephone,
                'adresse': obj.adresse_livraison,
            }
        return data

    @staticmethod
    def _eta_minutes(obj, liv):
        if liv.statut != 'en_livraison' or obj.latitude_livraison is None:
            return None
        from .utils import geo
        r = obj.restaurant
        lat = liv.latitude_actuelle if liv.latitude_actuelle is not None else (r.latitude if r else None)
        lon = liv.longitude_actuelle if liv.longitude_actuelle is not None else (r.longitude if r else None)
        if lat is None or lon is None:
            return None
        dist = geo.calculer_distance(lat, lon, obj.latitude_livraison, obj.longitude_livraison)
        return geo.estimer_temps_livraison(dist, temps_preparation_minutes=0)


class CommandeGroupeSerializer(serializers.ModelSerializer):
    """Panier multi-restaurant : les commandes qui ont pu être créées (une par
    restaurant livrable), plus le montant combiné à payer en une fois."""
    commandes = CommandeSerializer(many=True, read_only=True)
    # État du paiement unique du groupe (en_attente / complete / echouee…) :
    # permet à l'app de détecter un refus pendant un paiement « push ».
    paiement_statut = serializers.SerializerMethodField()

    class Meta:
        model = CommandeGroupe
        fields = ['id', 'montant_total', 'devise', 'paiement_confirme', 'paiement_statut', 'commandes', 'created_at']

    devise = serializers.SerializerMethodField()

    def get_devise(self, obj):
        # Un panier n'a qu'une devise (checkout_groupe refuse le mélange)
        premiere = obj.commandes.first()
        return premiere.devise if premiere else 'XAF'

    def get_paiement_statut(self, obj):
        paiement = getattr(obj, 'paiement', None)
        return paiement.statut if paiement else None


class MissionPoolSerializer(serializers.ModelSerializer):
    """Commande offerte au pool de livreurs indépendants, AVANT acceptation.

    N'expose rien d'identifiant sur le client (ni nom, ni téléphone, ni adresse
    exacte) : seulement une zone approximative. Les coordonnées précises et le
    contact n'apparaissent qu'une fois la mission acceptée (CommandeSerializer)."""

    restaurant = serializers.SerializerMethodField()
    zone_livraison = serializers.SerializerMethodField()
    nb_articles = serializers.SerializerMethodField()
    livraison_prevue_le = serializers.SerializerMethodField()

    class Meta:
        model = Commande
        fields = [
            'id', 'restaurant', 'zone_livraison', 'montant_total',
            'frais_livraison', 'part_livreur', 'nb_articles', 'created_at', 'devise',
            'livraison_prevue_le',
        ]

    def get_livraison_prevue_le(self, obj):
        return creneaux.iso_restaurant(obj)

    def get_restaurant(self, obj):
        r = obj.restaurant
        if not r:
            return None
        return {
            'nom': r.nom, 'adresse': r.adresse, 'ville': r.ville,
            'latitude': float(r.latitude) if r.latitude is not None else None,
            'longitude': float(r.longitude) if r.longitude is not None else None,
        }

    def get_zone_livraison(self, obj):
        # Dernier segment de l'adresse (quartier / ville), jamais l'adresse complète.
        bribe = (obj.adresse_livraison or '').split(',')[-1].strip()
        return bribe or (obj.restaurant.ville if obj.restaurant else '')

    def get_nb_articles(self, obj):
        return sum(l.quantite for l in obj.lignes.all())


class LivraisonSerializer(serializers.ModelSerializer):
    commande_details = CommandeSerializer(source='commande', read_only=True)

    class Meta:
        model = Livraison
        fields = [
            'id', 'commande', 'commande_details', 'livreur', 'statut',
            'latitude_actuelle', 'longitude_actuelle', 'estimated_delivery_time', 'delivered_at',
        ]


class LivraisonCourseSerializer(serializers.ModelSerializer):
    """Vue « livreur » d'une livraison : contient le code de confirmation à
    montrer au client (QR), sans ré-embarquer toute la commande."""

    class Meta:
        model = Livraison
        fields = [
            'id', 'commande', 'statut', 'code_confirmation', 'confirmee_par',
            'motif_sans_code', 'latitude_actuelle', 'longitude_actuelle',
            'estimated_delivery_time', 'delivered_at', 'created_at',
        ]


class AvisSerializer(serializers.ModelSerializer):
    class Meta:
        model = Avis
        fields = ['id', 'commande', 'client', 'restaurant', 'note', 'commentaire', 'reponse_restaurant', 'created_at']
        read_only_fields = ['client', 'restaurant']


class RestaurantMediaSerializer(serializers.ModelSerializer):
    url = serializers.SerializerMethodField()

    class Meta:
        model = RestaurantMedia
        fields = ['id', 'type', 'url', 'legende', 'ordre']

    def get_url(self, obj):
        return obj.fichier.url if obj.fichier else None


class ReservationSerializer(serializers.ModelSerializer):
    restaurant_nom = serializers.SerializerMethodField()
    devise = serializers.CharField(source='restaurant.devise', read_only=True, default='XAF')

    class Meta:
        model = Reservation
        fields = [
            'id', 'restaurant', 'restaurant_nom', 'nom', 'date_reservation',
            'nombre_personnes', 'statut', 'prix', 'code', 'notes', 'created_at', 'devise',
        ]
        read_only_fields = ['statut', 'prix', 'code', 'restaurant_nom', 'devise']

    def get_restaurant_nom(self, obj):
        return obj.restaurant.nom if obj.restaurant else None


class FavoriSerializer(serializers.ModelSerializer):
    plat_details = PlatSerializer(source='plat', read_only=True)

    class Meta:
        model = Favori
        fields = ['id', 'plat', 'plat_details', 'created_at']


class AbonnementSerializer(serializers.ModelSerializer):
    restaurant_details = RestaurantProfileSerializer(source='restaurant', read_only=True)

    class Meta:
        model = Abonnement
        fields = ['id', 'restaurant', 'restaurant_details', 'created_at']


class MessageSerializer(serializers.ModelSerializer):
    image = serializers.SerializerMethodField()

    class Meta:
        model = Message
        fields = ['id', 'sender', 'texte', 'image', 'is_read', 'created_at']

    def get_image(self, obj):
        return obj.image.url if obj.image else None


class ConversationSerializer(serializers.ModelSerializer):
    plat_details = PlatSerializer(source='plat', read_only=True)
    restaurant_nom = serializers.SerializerMethodField()
    dernier_message = serializers.SerializerMethodField()
    non_lus = serializers.SerializerMethodField()

    class Meta:
        model = Conversation
        fields = [
            'id', 'plat', 'plat_details', 'restaurant', 'restaurant_nom',
            'dernier_message', 'non_lus', 'updated_at',
        ]

    def get_restaurant_nom(self, obj):
        return obj.restaurant.nom if obj.restaurant else None

    def get_dernier_message(self, obj):
        last = obj._dernier if hasattr(obj, '_dernier') else obj.messages.last()  # préchargé par la vue
        return MessageSerializer(last).data if last else None

    def get_non_lus(self, obj):
        if hasattr(obj, '_non_lus'):
            return obj._non_lus
        return obj.messages.filter(sender='restaurant', is_read=False).count()
