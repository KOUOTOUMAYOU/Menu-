"""Moments de repas (petit-déjeuner, déjeuner, dîner…) et bannières horaires.

· MomentRepas : liste gérée par l'admin. Le restaurant coche, pour chaque
  plat, les moments où il le sert (Plat.moments).
· BanniereMoment : bannière animée de l'accueil client, programmée sur une
  plage horaire (et des jours, des dates, une zone). Un clic ouvre la page
  des plats de ses moments. Le style (fond, couleurs, icône, animation) est
  entièrement réglé par l'admin.

Les horaires sont évalués à l'heure LOCALE du téléphone : l'API renvoie les
bannières candidates (ciblage, dates) et l'app choisit celles de l'instant.
"""

from django.db import models

from .models_bannieres import ZoneCiblage, a_un_cercle, ciblage_correspond, hex_color


class MomentRepas(models.Model):
    nom = models.CharField(max_length=60)
    icone = models.CharField(max_length=50, blank=True)  # clé Lucide (core/categories_icones.py)
    ordre = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        verbose_name = 'Moment de repas'
        verbose_name_plural = 'Moments de repas'
        ordering = ['ordre', 'id']

    def __str__(self):
        return self.nom


class BanniereMoment(models.Model):
    ANIMATION_CHOICES = [
        ('lever_soleil', 'Lever de soleil'),
        ('soleil_zenith', 'Soleil rayonnant'),
        ('apres_midi', 'Après-midi nuageux'),
        ('coucher_soleil', 'Coucher de soleil'),
        ('nuit_etoilee', 'Lune, étoiles et étoiles filantes'),
        ('vapeur', 'Vapeur (café, plat chaud)'),
        ('braises', 'Braises et étincelles'),
        ('confettis', 'Confettis festifs'),
        ('aucune', 'Aucune animation'),
    ]
    VITESSE_CHOICES = [('lente', 'Lente'), ('normale', 'Normale'), ('rapide', 'Rapide')]
    FOND_CHOICES = [('image', 'Image'), ('couleur', 'Couleur unie'), ('degrade', 'Dégradé')]
    POSITION_CHOICES = [('droite', 'À droite'), ('gauche', 'À gauche')]

    nom_interne = models.CharField(max_length=100)
    moments = models.ManyToManyField(MomentRepas, related_name='bannieres')

    # ── Textes ──
    badge = models.CharField(max_length=40, blank=True)
    titre = models.CharField(max_length=80)
    sous_titre = models.CharField(max_length=160, blank=True)
    texte_couleur = models.CharField(max_length=7, default='#ffffff', validators=[hex_color])
    icone = models.CharField(max_length=50, blank=True)
    bouton_texte = models.CharField(max_length=30, default='Voir les plats')
    bouton_fond_couleur = models.CharField(max_length=7, default='#ffffff', validators=[hex_color])
    bouton_texte_couleur = models.CharField(max_length=7, default='#f26a1b', validators=[hex_color])

    # ── Fond ──
    fond_type = models.CharField(max_length=10, choices=FOND_CHOICES, default='degrade')
    fond_image = models.ImageField(upload_to='bannieres_moments/', blank=True, null=True)
    fond_couleur = models.CharField(max_length=7, default='#1f8a4c', validators=[hex_color])
    fond_degrade_debut = models.CharField(max_length=7, default='#f7891b', validators=[hex_color])
    fond_degrade_fin = models.CharField(max_length=7, default='#7d2a0d', validators=[hex_color])
    # Voile sombre par-dessus l'image, pour la lisibilité du texte (0 à 80 %)
    voile_opacite = models.PositiveSmallIntegerField(default=35)

    # ── Animation ──
    animation = models.CharField(max_length=20, choices=ANIMATION_CHOICES, default='lever_soleil')
    anim_couleur_1 = models.CharField(max_length=7, default='#ffd166', validators=[hex_color])  # astre / particules
    anim_couleur_2 = models.CharField(max_length=7, default='#ffffff', validators=[hex_color])  # rayons / étoiles / nuages
    anim_vitesse = models.CharField(max_length=10, choices=VITESSE_CHOICES, default='normale')
    anim_intensite = models.PositiveSmallIntegerField(default=2)  # 1 à 3 : densité des particules
    anim_position = models.CharField(max_length=10, choices=POSITION_CHOICES, default='droite')

    # ── Programmation (heure locale du téléphone) ──
    # heure_fin < heure_debut = plage qui passe minuit (ex. 22h → 02h)
    heure_debut = models.TimeField()
    heure_fin = models.TimeField()
    jours = models.JSONField(default=list, blank=True)  # 0 = lundi … 6 = dimanche ; vide = tous
    date_debut = models.DateField(null=True, blank=True)
    date_fin = models.DateField(null=True, blank=True)

    # ── Ciblage (cf. Banniere : aucun critère = partout) ──
    cible_pays = models.JSONField(default=list, blank=True)
    cible_villes = models.JSONField(default=list, blank=True)
    cible_zones = models.ManyToManyField(ZoneCiblage, blank=True, related_name='bannieres_moments')
    cercle_lat = models.FloatField(null=True, blank=True)
    cercle_lon = models.FloatField(null=True, blank=True)
    cercle_rayon_km = models.FloatField(null=True, blank=True)

    ordre = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Bannière de moment'
        verbose_name_plural = 'Bannières de moment'
        ordering = ['ordre', 'id']

    def __str__(self):
        return self.nom_interne

    @property
    def a_un_cercle(self):
        return a_un_cercle(self)

    def correspond(self, pays='', ville='', lat=None, lon=None, zones=None):
        return ciblage_correspond(self, pays, ville, lat, lon, zones)

    def est_active_a(self, moment):
        """Programmée à cet instant (datetime local naïf) ? Sert à l'admin
        (aperçu « en ce moment ») et aux tests ; l'app applique la même règle."""
        if self.date_debut and moment.date() < self.date_debut:
            return False
        if self.date_fin and moment.date() > self.date_fin:
            return False
        h = moment.time()
        if self.heure_debut <= self.heure_fin:
            dans_plage, jour = self.heure_debut <= h < self.heure_fin, moment.weekday()
        else:  # passe minuit : après minuit, c'est la plage commencée la veille
            apres_minuit = h < self.heure_fin
            dans_plage = h >= self.heure_debut or apres_minuit
            jour = (moment.weekday() - 1) % 7 if apres_minuit else moment.weekday()
        return dans_plage and (not self.jours or jour in self.jours)


class StatBanniereMoment(models.Model):
    """Affichages et clics par bannière et par jour."""

    banniere = models.ForeignKey(BanniereMoment, on_delete=models.CASCADE, related_name='stats')
    jour = models.DateField()
    affichages = models.PositiveIntegerField(default=0)
    clics = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['banniere', 'jour'], name='stat_banniere_moment_jour')]
