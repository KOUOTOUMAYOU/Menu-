"""Formulaires de collecte de données (enquêtes) créés par l'admin.

Un formulaire est montré en popup dans l'app aux clients connectés qu'il
cible (pays / ville / zone / cercle — même logique que les bannières). Le
client répond, ou ferme : la fermeture est enregistrée comme « Non
intéressé ». Une seule soumission par client et par formulaire (mise à jour
en place si le formulaire est ré-affiché puis rempli).
"""

from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone

from .models_bannieres import ZoneCiblage, a_un_cercle, ciblage_correspond

ICONE_TYPE_CHOICES = [
    ('aucune', 'Aucune'),
    ('icone', 'Icône'),
    ('image', 'Image'),
]


class FormulaireCollecte(models.Model):
    REAFFICHAGE_CHOICES = [
        ('jamais', 'Jamais (une seule fois)'),
        ('apres_jours', 'Après N jours si le client a fermé'),
    ]

    titre = models.CharField(max_length=150)
    description = models.TextField(blank=True)
    image_entete = models.ImageField(upload_to='collecte/entetes/', blank=True, null=True)

    # ── Diffusion ─────────────────────────────────────────────
    is_active = models.BooleanField(default=False)
    date_debut = models.DateTimeField(null=True, blank=True)
    date_fin = models.DateTimeField(null=True, blank=True)
    # Arrêt automatique après N réponses complètes (vide = illimité)
    plafond_reponses = models.PositiveIntegerField(null=True, blank=True)
    # Plus grand = montré en premier quand plusieurs formulaires visent le même client
    priorite = models.PositiveSmallIntegerField(default=0)
    reaffichage = models.CharField(max_length=12, choices=REAFFICHAGE_CHOICES, default='jamais')
    reaffichage_jours = models.PositiveSmallIntegerField(default=7)

    # ── Ciblage (cf. Banniere : aucun critère = partout) ──────
    cible_pays = models.JSONField(default=list, blank=True)
    cible_villes = models.JSONField(default=list, blank=True)
    cible_zones = models.ManyToManyField(ZoneCiblage, blank=True, related_name='formulaires')
    cercle_lat = models.FloatField(null=True, blank=True)
    cercle_lon = models.FloatField(null=True, blank=True)
    cercle_rayon_km = models.FloatField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Formulaire de collecte'
        verbose_name_plural = 'Formulaires de collecte'
        ordering = ['-created_at']

    def __str__(self):
        return self.titre

    @property
    def a_un_cercle(self):
        return a_un_cercle(self)

    def correspond(self, pays='', ville='', lat=None, lon=None, zones=None):
        return ciblage_correspond(self, pays, ville, lat, lon, zones)

    def nb_completes(self):
        return self.reponses.filter(statut=ReponseCollecte.STATUT_COMPLETE).count()

    def etat(self, maintenant=None):
        """Libellé de diffusion : brouillon, programmé, en cours, terminé, plafond atteint."""
        maintenant = maintenant or timezone.now()
        if not self.is_active:
            return 'inactif'
        if self.date_debut and maintenant < self.date_debut:
            return 'programme'
        if self.date_fin and maintenant > self.date_fin:
            return 'termine'
        if self.plafond_reponses and self.nb_completes() >= self.plafond_reponses:
            return 'plafond'
        return 'en_cours'


class QuestionCollecte(models.Model):
    TYPE_CHOICES = [
        ('texte_court', 'Texte court'),
        ('texte_long', 'Texte long'),
        ('choix_unique', 'Choix unique'),
        ('choix_multiple', 'Cases à cocher'),
        ('liste', 'Liste déroulante'),
        ('grille_images', "Grille d'images"),
        ('note', 'Note (étoiles 1 à 5)'),
        ('echelle', 'Échelle 0 à 10'),
        ('oui_non', 'Oui / Non'),
        ('nombre', 'Nombre'),
        ('date', 'Date'),
    ]
    # Types dont la réponse se choisit parmi des options
    TYPES_A_OPTIONS = {'choix_unique', 'choix_multiple', 'liste', 'grille_images'}

    formulaire = models.ForeignKey(FormulaireCollecte, on_delete=models.CASCADE, related_name='questions')
    ordre = models.PositiveSmallIntegerField(default=0)
    texte = models.CharField(max_length=300)
    aide = models.CharField(max_length=300, blank=True)
    type = models.CharField(max_length=20, choices=TYPE_CHOICES, default='choix_unique')
    obligatoire = models.BooleanField(default=True)
    # Grille d'images : plusieurs cartes sélectionnables à la fois ?
    multiple = models.BooleanField(default=False)
    icone_type = models.CharField(max_length=10, choices=ICONE_TYPE_CHOICES, default='aucune')
    icone = models.CharField(max_length=50, blank=True)  # clé Lucide (core/categories_icones.py)
    image = models.ImageField(upload_to='collecte/questions/', blank=True, null=True)

    class Meta:
        ordering = ['ordre', 'id']

    def __str__(self):
        return self.texte

    @property
    def a_options(self):
        return self.type in self.TYPES_A_OPTIONS

    @property
    def choix_multiples(self):
        return self.type == 'choix_multiple' or (self.type == 'grille_images' and self.multiple)


class OptionCollecte(models.Model):
    question = models.ForeignKey(QuestionCollecte, on_delete=models.CASCADE, related_name='options')
    ordre = models.PositiveSmallIntegerField(default=0)
    libelle = models.CharField(max_length=200)
    icone_type = models.CharField(max_length=10, choices=ICONE_TYPE_CHOICES, default='aucune')
    icone = models.CharField(max_length=50, blank=True)
    image = models.ImageField(upload_to='collecte/options/', blank=True, null=True)

    class Meta:
        ordering = ['ordre', 'id']

    def __str__(self):
        return self.libelle


class ReponseCollecte(models.Model):
    """Soumission d'un client pour un formulaire (une seule par couple)."""

    STATUT_COMPLETE = 'complete'
    STATUT_NON_INTERESSE = 'non_interesse'
    STATUT_CHOICES = [
        (STATUT_COMPLETE, 'Complété'),
        (STATUT_NON_INTERESSE, 'Non intéressé'),
    ]

    formulaire = models.ForeignKey(FormulaireCollecte, on_delete=models.CASCADE, related_name='reponses')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='reponses_collecte')
    statut = models.CharField(max_length=15, choices=STATUT_CHOICES)
    # Localisation au moment de la réponse (filtres de l'analytique)
    pays_code = models.CharField(max_length=2, blank=True)
    ville = models.CharField(max_length=100, blank=True)
    nb_fermetures = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']
        constraints = [
            models.UniqueConstraint(fields=['formulaire', 'user'], name='reponse_collecte_unique'),
        ]

    def __str__(self):
        return f'{self.user} → {self.formulaire} ({self.statut})'

    def bloque_affichage(self, maintenant=None):
        """Ce client ne doit-il PAS revoir le formulaire maintenant ?"""
        if self.statut == self.STATUT_COMPLETE:
            return True
        f = self.formulaire
        if f.reaffichage != 'apres_jours':
            return True
        maintenant = maintenant or timezone.now()
        return self.updated_at > maintenant - timedelta(days=f.reaffichage_jours)


class ReponseQuestion(models.Model):
    soumission = models.ForeignKey(ReponseCollecte, on_delete=models.CASCADE, related_name='details')
    question = models.ForeignKey(QuestionCollecte, on_delete=models.CASCADE, related_name='reponses')
    texte = models.TextField(blank=True)
    nombre = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
    date = models.DateField(null=True, blank=True)
    options = models.ManyToManyField(OptionCollecte, blank=True, related_name='reponses')

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['soumission', 'question'], name='reponse_question_unique'),
        ]
