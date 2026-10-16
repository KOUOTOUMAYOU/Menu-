"""Agrégateurs de paiement multi-pays (CamerPay, CinetPay, Campay, PawaPay).

L'admin décide, pour chaque PAYS (et éventuellement chaque VILLE) et chaque
OPÉRATEUR Mobile Money, quel agrégateur encaisse, avec un ordre de secours :
le routeur (core/paiements/routeur.py) prend le premier disponible et bascule
automatiquement sur le suivant si le lancement échoue.

Les identifiants (clés API, secrets) ne sont JAMAIS stockés ici : ils restent
dans le .env, la base ne garde que l'état opérationnel (actif, maintenance).
"""
from django.db import models

from .models_bannieres import normaliser_ville


class Agregateur(models.Model):
    CAMERPAY = 'camerpay'
    CINETPAY = 'cinetpay'
    CAMPAY = 'campay'
    PAWAPAY = 'pawapay'
    CODE_CHOICES = [
        (CAMERPAY, 'CamerPay'),
        (CINETPAY, 'CinetPay'),
        (CAMPAY, 'Campay'),
        (PAWAPAY, 'PawaPay'),
    ]

    code = models.CharField(max_length=20, choices=CODE_CHOICES, unique=True)
    actif = models.BooleanField(default=False)
    # Maintenance : l'agrégateur reste configuré mais n'est plus proposé par
    # le routeur (bascule immédiate vers le secours) — utile en période de crise.
    en_maintenance = models.BooleanField(default=False)
    note_maintenance = models.CharField(max_length=200, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Agrégateur de paiement'
        verbose_name_plural = 'Agrégateurs de paiement'
        ordering = ['code']

    def __str__(self):
        return self.get_code_display()


class Operateur(models.Model):
    """Opérateur Mobile Money (MTN MoMo, Orange Money, Wave…). Le code est
    l'identifiant échangé avec l'app et traduit par chaque adaptateur."""

    code = models.SlugField(max_length=30, unique=True)
    nom = models.CharField(max_length=60)
    couleur = models.CharField(max_length=7, default='#f26a1b')
    logo = models.ImageField(upload_to='operateurs/', blank=True, null=True)
    # Indication affichée sous le champ numéro (ex. « 6 7X XX XX XX »)
    format_numero = models.CharField(max_length=40, blank=True)
    actif = models.BooleanField(default=True)
    ordre = models.PositiveSmallIntegerField(default=0)

    class Meta:
        verbose_name = 'Opérateur Mobile Money'
        verbose_name_plural = 'Opérateurs Mobile Money'
        ordering = ['ordre', 'nom']

    def __str__(self):
        return self.nom


class PaysPaiement(models.Model):
    """Pays où l'encaissement en ligne est ouvert, avec sa devise."""

    pays_code = models.CharField(max_length=2, unique=True)
    devise = models.CharField(max_length=3, default='XAF')
    indicatif = models.CharField(max_length=5, blank=True, help_text='Ex. 237 (sans +)')
    actif = models.BooleanField(default=True)

    class Meta:
        verbose_name = 'Pays de paiement'
        verbose_name_plural = 'Pays de paiement'
        ordering = ['pays_code']

    def __str__(self):
        return self.pays_code


class OperateurPays(models.Model):
    """« Dans ce pays, cet opérateur est autorisé » (décision de l'admin).
    Un opérateur n'est proposé aux clients (et aux restaurants pour leurs
    retraits) que s'il est autorisé dans le pays ET servi par une route.
    Créer une route l'autorise automatiquement, sauf refus explicite."""

    pays_code = models.CharField(max_length=2, db_index=True)
    operateur = models.ForeignKey(Operateur, on_delete=models.CASCADE, related_name='pays_autorises')
    actif = models.BooleanField(default=True)
    # Format propre au pays (« 07 XX XX XX XX » en Côte d'Ivoire) ; vide = celui de l'opérateur
    format_numero = models.CharField(max_length=40, blank=True)

    class Meta:
        verbose_name = 'Opérateur autorisé par pays'
        verbose_name_plural = 'Opérateurs autorisés par pays'
        ordering = ['pays_code', 'operateur__ordre']
        constraints = [models.UniqueConstraint(fields=['pays_code', 'operateur'], name='operateur_pays_unique')]

    def __str__(self):
        return f'{self.pays_code} · {self.operateur} ({"autorisé" if self.actif else "refusé"})'


SENS_ENCAISSEMENT = 'encaissement'
SENS_RETRAIT = 'retrait'
SENS_CHOICES = [
    (SENS_ENCAISSEMENT, 'Encaissement (paiement des clients)'),
    (SENS_RETRAIT, 'Retrait (versement aux restaurants et livreurs)'),
]


class RoutePaiement(models.Model):
    """« Dans ce pays (cette ville), cet opérateur passe par cet agrégateur,
    avec cette priorité ». Ville vide = tout le pays ; une règle de ville
    remplace celles du pays pour cette ville. Encaissements et retraits ont
    leurs propres routes : un versement part du SOLDE détenu chez
    l'agrégateur, qui n'est pas forcément celui qui encaisse."""

    sens = models.CharField(max_length=12, choices=SENS_CHOICES, default=SENS_ENCAISSEMENT, db_index=True)
    pays_code = models.CharField(max_length=2)
    ville = models.CharField(max_length=100, blank=True)
    ville_normalisee = models.CharField(max_length=100, blank=True, editable=False, db_index=True)
    operateur = models.ForeignKey(Operateur, on_delete=models.CASCADE, related_name='routes')
    agregateur = models.ForeignKey(Agregateur, on_delete=models.CASCADE, related_name='routes')
    priorite = models.PositiveSmallIntegerField(default=1, help_text='1 = principal, 2 = premier secours…')
    actif = models.BooleanField(default=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Route de paiement'
        verbose_name_plural = 'Routes de paiement'
        ordering = ['pays_code', 'ville_normalisee', 'operateur__ordre', 'priorite']
        constraints = [
            models.UniqueConstraint(
                fields=['sens', 'pays_code', 'ville_normalisee', 'operateur', 'agregateur'],
                name='route_paiement_unique_par_sens',
            ),
        ]
        indexes = [models.Index(fields=['pays_code', 'ville_normalisee'])]

    def save(self, *args, **kwargs):
        self.ville = ' '.join((self.ville or '').split())
        self.ville_normalisee = normaliser_ville(self.ville)
        super().save(*args, **kwargs)
        # Une route autorise son opérateur dans le pays (un refus explicite reste un refus)
        OperateurPays.objects.get_or_create(pays_code=self.pays_code, operateur=self.operateur)

    def __str__(self):
        lieu = f'{self.pays_code}/{self.ville}' if self.ville else self.pays_code
        sens = ' [retrait]' if self.sens == SENS_RETRAIT else ''
        return f'{lieu} · {self.operateur} → {self.agregateur} (#{self.priorite}){sens}'


class TentativePaiement(models.Model):
    """Journal de chaque lancement de paiement : sert aux statistiques de
    santé des agrégateurs (page admin), au disjoncteur et à la réconciliation
    des paiements restés en attente (webhook perdu)."""

    STATUT_CHOICES = [
        ('echec_lancement', 'Échec du lancement'),
        ('en_attente', 'En attente'),
        ('complete', 'Payé'),
        ('echouee', 'Échoué'),
        ('remboursee', 'Remboursé'),
    ]
    OBJET_CHOICES = [
        ('commande', 'Commande'),
        ('groupe', 'Panier multi-restaurants'),
        ('reservation', 'Réservation'),
        ('retrait_restaurant', 'Retrait restaurant'),
        ('paiement_livreur', 'Paiement livreur'),
        ('remboursement', 'Remboursement client'),
    ]

    sens = models.CharField(max_length=12, choices=SENS_CHOICES, default=SENS_ENCAISSEMENT, db_index=True)
    reference = models.CharField(max_length=100, db_index=True)
    objet = models.CharField(max_length=20, choices=OBJET_CHOICES)
    agregateur = models.CharField(max_length=20, db_index=True)
    operateur = models.CharField(max_length=30, blank=True)
    pays_code = models.CharField(max_length=2, blank=True)
    ville = models.CharField(max_length=100, blank=True)
    montant = models.DecimalField(max_digits=12, decimal_places=0)
    devise = models.CharField(max_length=3, default='XAF')
    flux = models.CharField(max_length=12, blank=True)  # redirection / push
    statut = models.CharField(max_length=20, choices=STATUT_CHOICES, default='en_attente', db_index=True)
    provider_reference = models.CharField(max_length=100, blank=True, db_index=True)
    # Identifiant unique envoyé à l'agrégateur pour CETTE tentative (permet de
    # retrouver un versement dont la réponse s'est perdue)
    reference_externe = models.CharField(max_length=64, blank=True, db_index=True)
    # Secret d'authentification du webhook de CETTE transaction (CinetPay)
    jeton_notification = models.CharField(max_length=255, blank=True, editable=False)
    erreur = models.CharField(max_length=300, blank=True)
    duree_ms = models.PositiveIntegerField(default=0)
    bascule = models.BooleanField(default=False, help_text='Lancée en secours après l\'échec d\'un autre agrégateur')
    derniere_verification = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Tentative de paiement'
        verbose_name_plural = 'Tentatives de paiement'
        ordering = ['-created_at']
        indexes = [models.Index(fields=['agregateur', 'created_at'])]

    def __str__(self):
        return f'{self.reference} via {self.agregateur} ({self.statut})'


class AlerteAdmin(models.Model):
    """Notification affichée dans l'espace admin (cloche de la barre latérale)."""

    NIVEAU_CHOICES = [('info', 'Information'), ('avertissement', 'Avertissement'), ('critique', 'Critique')]
    CATEGORIE_CHOICES = [
        ('paiement', 'Paiements'),
        ('livraison', 'Livraisons'),
        ('securite', 'Sécurité'),
        ('systeme', 'Système'),
    ]

    niveau = models.CharField(max_length=15, choices=NIVEAU_CHOICES, default='info')
    categorie = models.CharField(max_length=15, choices=CATEGORIE_CHOICES, default='systeme')
    titre = models.CharField(max_length=160)
    message = models.TextField(blank=True)
    donnees = models.JSONField(default=dict, blank=True)
    lue = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = 'Alerte admin'
        verbose_name_plural = 'Alertes admin'
        ordering = ['-created_at']

    def __str__(self):
        return self.titre


class DestinataireAlerte(models.Model):
    """Adresse qui reçoit les e-mails d'urgence, par catégorie."""

    email = models.EmailField(unique=True)
    nom = models.CharField(max_length=100, blank=True)
    actif = models.BooleanField(default=True)
    # Catégories reçues (cf. AlerteAdmin.CATEGORIE_CHOICES)
    categories = models.JSONField(default=list, blank=True)
    niveau_minimum = models.CharField(max_length=15, choices=AlerteAdmin.NIVEAU_CHOICES, default='avertissement')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Destinataire d'alertes"
        verbose_name_plural = "Destinataires d'alertes"
        ordering = ['email']

    def __str__(self):
        return self.email

    def recoit(self, categorie, niveau):
        ordre = {'info': 0, 'avertissement': 1, 'critique': 2}
        return (
            self.actif
            and (not self.categories or categorie in self.categories)
            and ordre.get(niveau, 0) >= ordre.get(self.niveau_minimum, 1)
        )


class RemboursementClient(models.Model):
    """Remboursement d'un client par un admin (litige, différend, erreur).

    PawaPay : vrai remboursement du dépôt (API /v2/refunds). Autres agrégateurs
    (sans API de remboursement) : versement Mobile Money vers le client via
    les routes « retrait ». Le coût est imputé au restaurant, à la plateforme
    ou partagé ; la part du restaurant est déduite de son solde de retrait."""

    OBJET_CHOICES = [('commande', 'Commande'), ('groupe', 'Panier multi-restaurants'), ('reservation', 'Réservation')]
    MODE_CHOICES = [
        ('api', 'Remboursement agrégateur'),       # PawaPay /v2/refunds
        ('versement', 'Versement Mobile Money'),   # routes « retrait »
        ('manuel', 'Versement manuel'),            # aucun agrégateur disponible
    ]
    STATUT_CHOICES = [
        ('en_cours', 'En cours'),
        ('rembourse', 'Remboursé'),
        ('echoue', 'Échoué'),
        ('a_traiter', 'À verser à la main'),
    ]
    IMPUTATION_CHOICES = [
        ('plateforme', 'Plateforme'),
        ('restaurant', 'Restaurant'),
        ('partage', 'Partagé'),
    ]
    STATUTS_ACTIFS = ('en_cours', 'rembourse', 'a_traiter')  # comptent dans le montant déjà remboursé

    # Paiement d'origine
    objet = models.CharField(max_length=12, choices=OBJET_CHOICES)
    reference_paiement = models.CharField(max_length=100, db_index=True)
    agregateur_paiement = models.CharField(max_length=20, blank=True)
    montant_paye = models.DecimalField(max_digits=12, decimal_places=0)
    client = models.ForeignKey('core.User', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='remboursements_recus')
    # Remboursement
    montant = models.DecimalField(max_digits=12, decimal_places=0)
    devise = models.CharField(max_length=3, default='XAF')
    telephone = models.CharField(max_length=30, blank=True)
    operateur = models.CharField(max_length=30, blank=True)
    motif = models.TextField()
    imputation = models.CharField(max_length=12, choices=IMPUTATION_CHOICES, default='plateforme')
    restaurant = models.ForeignKey('core.RestaurantProfile', on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name='remboursements_imputes')
    part_restaurant = models.DecimalField(max_digits=12, decimal_places=0, default=0)
    # Exécution
    mode = models.CharField(max_length=10, choices=MODE_CHOICES, default='versement')
    statut = models.CharField(max_length=12, choices=STATUT_CHOICES, default='en_cours', db_index=True)
    agregateur = models.CharField(max_length=20, blank=True)
    provider_reference = models.CharField(max_length=100, blank=True)
    message = models.CharField(max_length=300, blank=True)
    reference_manuelle = models.CharField(max_length=100, blank=True, help_text='Référence de l’opération faite à la main')
    cree_par = models.ForeignKey('core.User', on_delete=models.SET_NULL, null=True, related_name='remboursements_crees')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = 'Remboursement client'
        verbose_name_plural = 'Remboursements clients'
        ordering = ['-created_at']

    @property
    def reference(self):
        return f'REMB-{self.pk}'

    def __str__(self):
        return f'{self.reference} — {self.montant} {self.devise} ({self.get_statut_display()})'
