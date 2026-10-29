# ═══════════════════════════════════════════════════════════
#  Créneaux de livraison — heures où un restaurant (ou un plat)
#  peut être livré ou retiré, jour par jour.
#
#  · Un restaurant SANS créneau livre à toute heure (comportement
#    historique : rien ne change pour les restaurants existants).
#  · Un plat SANS créneau suit son restaurant ; un plat AVEC créneaux
#    n'est livrable qu'à l'intersection des siens et de ceux du restaurant.
#  · Les heures sont celles du pays du restaurant (core/creneaux.py).
#
#  Toute la logique (évaluation, heures proposées, validation au
#  checkout) vit dans core/creneaux.py ; ce fichier ne porte que la donnée.
# ═══════════════════════════════════════════════════════════

from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q

JOURS = [
    (0, 'Lundi'), (1, 'Mardi'), (2, 'Mercredi'), (3, 'Jeudi'),
    (4, 'Vendredi'), (5, 'Samedi'), (6, 'Dimanche'),
]


class CreneauLivraison(models.Model):
    """Une plage horaire d'un jour de la semaine.

    `fin` <= `debut` : la plage passe minuit (22:00 → 02:00 finit le lendemain).
    `fin` == `debut` : la journée entière à partir de `debut` (24 h).
    """
    restaurant = models.ForeignKey(
        'core.RestaurantProfile', on_delete=models.CASCADE, null=True, blank=True, related_name='creneaux',
    )
    plat = models.ForeignKey(
        'core.Plat', on_delete=models.CASCADE, null=True, blank=True, related_name='creneaux',
    )
    jour = models.PositiveSmallIntegerField(choices=JOURS)
    debut = models.TimeField()
    fin = models.TimeField()

    class Meta:
        verbose_name = 'Créneau de livraison'
        verbose_name_plural = 'Créneaux de livraison'
        ordering = ['jour', 'debut']
        constraints = [
            # Rattaché à un restaurant OU à un plat, jamais aux deux ni à aucun.
            models.CheckConstraint(
                condition=(Q(restaurant__isnull=False, plat__isnull=True)
                           | Q(restaurant__isnull=True, plat__isnull=False)),
                name='creneau_restaurant_xor_plat',
            ),
            models.CheckConstraint(condition=Q(jour__lte=6), name='creneau_jour_valide'),
        ]

    def clean(self):
        if bool(self.restaurant_id) == bool(self.plat_id):
            raise ValidationError('Un créneau appartient soit à un restaurant, soit à un plat.')

    def __str__(self):
        cible = self.plat or self.restaurant
        return f"{cible} — {self.get_jour_display()} {self.debut:%H:%M}–{self.fin:%H:%M}"
