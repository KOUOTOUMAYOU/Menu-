"""Remboursement des clients par l'admin (litige, différend, erreur).

- Paiement PawaPay : vrai remboursement du dépôt (POST /v2/refunds) — l'argent
  retourne au numéro qui a payé, total ou partiel.
- Autres agrégateurs (pas d'API de remboursement) : versement Mobile Money
  vers le numéro du client par les routes « retrait » (mêmes protections :
  identifiant unique par tentative, jamais de renvoi ailleurs en cas de doute).
- Aucun agrégateur disponible : « à verser à la main », l'admin confirme ensuite.

Le montant remboursable est verrouillé en base (select_for_update sur le
paiement d'origine) : deux admins ou un double clic ne peuvent pas dépasser
ce qui a été payé.
"""
from dataclasses import dataclass, field
from decimal import Decimal

from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from . import routeur, versements
from .base import ECHEC, EN_COURS, VERSE
from .registre import adaptateur

AGREGATEURS_AVEC_API = {'pawapay'}


class RemboursementImpossible(Exception):
    pass


@dataclass
class PaiementSource:
    objet: str                    # commande / groupe / reservation
    reference: str                # EEUEZ-… / EEUEZG-… / RESA-…
    montant_paye: int
    devise: str
    agregateur: str
    provider_reference: str
    operateur: str
    client: object
    pays_code: str
    ville: str
    date: object
    restaurants: list = field(default_factory=list)   # [(RestaurantProfile, commande_id | None)]
    deja_rembourse: int = 0

    @property
    def restant(self):
        return max(0, self.montant_paye - self.deja_rembourse)

    @property
    def telephone_defaut(self):
        return getattr(self.client, 'telephone', '') or ''

    @property
    def mode_prevu(self):
        return 'api' if self.agregateur in AGREGATEURS_AVEC_API and self.provider_reference else 'versement'


def _deja_rembourse(reference):
    from core.models import RemboursementClient
    total = (RemboursementClient.objects.filter(reference_paiement=reference,
                                                statut__in=RemboursementClient.STATUTS_ACTIFS)
             .aggregate(t=Sum('montant'))['t'])
    return int(total or 0)


def _modele_et_filtre(reference):
    from core.models import Reservation, Transaction
    from core.models_commande_groupe import PaiementGroupe
    if reference.startswith('RESA-'):
        return Reservation, {'pk': reference[5:] if reference[5:].isdigit() else None, 'statut': 'payee'}
    if reference.startswith('EEUEZG-'):
        return PaiementGroupe, {'reference': reference, 'statut': 'complete'}
    return Transaction, {'reference': reference, 'type': 'paiement_client', 'statut': 'complete'}


def source(reference, verrou=False):
    """Le paiement d'origine (payé), ou None."""
    modele, filtre = _modele_et_filtre(reference or '')
    if filtre.get('pk', 1) is None:
        return None
    qs = modele.objects.select_for_update() if verrou else modele.objects
    obj = qs.filter(**filtre).first()
    if obj is None:
        return None
    if reference.startswith('RESA-'):
        resto = obj.restaurant
        pays, ville = routeur.lieu_du_restaurant(resto)
        src = PaiementSource('reservation', reference, int(obj.prix), routeur.devise_du_pays(pays), obj.agregateur or 'camerpay',
                             obj.provider_reference, obj.operateur, obj.client, pays, ville, obj.created_at,
                             [(resto, None)])
    elif reference.startswith('EEUEZG-'):
        commandes = list(obj.groupe.commandes.select_related('restaurant'))
        resto0 = commandes[0].restaurant if commandes else None
        pays, ville = routeur.lieu_du_restaurant(resto0)
        src = PaiementSource('groupe', reference, int(obj.montant), routeur.devise_du_pays(pays), obj.agregateur or 'camerpay',
                             obj.provider_reference, obj.operateur, obj.groupe.client, pays, ville, obj.created_at,
                             [(c.restaurant, c.pk) for c in commandes])
    else:
        commande = obj.commande
        pays, ville = routeur.lieu_du_restaurant(commande.restaurant)
        src = PaiementSource('commande', reference, int(obj.montant), routeur.devise_du_pays(pays), obj.agregateur or 'camerpay',
                             obj.provider_reference, obj.operateur, commande.client, pays, ville, obj.created_at,
                             [(commande.restaurant, commande.pk)])
    src.deja_rembourse = _deja_rembourse(reference)
    return src


def rechercher(q, limite=30):
    """Paiements payés correspondant à une recherche (référence, e-mail, téléphone, n° de commande)."""
    from core.models import Reservation, Transaction
    from core.models_commande_groupe import PaiementGroupe
    q = (q or '').strip()
    if len(q) < 2:
        return []
    refs = []
    filtre_tx = Q(reference__icontains=q) | Q(provider_reference__iexact=q) | Q(commande__client__email__icontains=q) \
        | Q(commande__client__telephone__icontains=q)
    filtre_gr = Q(reference__icontains=q) | Q(provider_reference__iexact=q) | Q(groupe__client__email__icontains=q) \
        | Q(groupe__client__telephone__icontains=q)
    if q.lstrip('#').isdigit():
        n = int(q.lstrip('#'))
        filtre_tx |= Q(commande_id=n)
        filtre_gr |= Q(groupe__commandes__id=n) | Q(groupe_id=n)
    refs += list(Transaction.objects.filter(filtre_tx, type='paiement_client', statut='complete', commande__groupe__isnull=True)
                 .exclude(reference='').order_by('-created_at').values_list('reference', flat=True)[:limite])
    refs += list(PaiementGroupe.objects.filter(filtre_gr, statut='complete').exclude(reference='')
                 .order_by('-created_at').values_list('reference', flat=True).distinct()[:limite])
    filtre_resa = Q(client__email__icontains=q) | Q(provider_reference__iexact=q) | Q(nom__icontains=q)
    if q.upper().startswith('RESA-') and q[5:].isdigit():
        filtre_resa |= Q(pk=int(q[5:]))
    refs += [f'RESA-{pk}' for pk in Reservation.objects.filter(filtre_resa, statut='payee')
             .order_by('-created_at').values_list('pk', flat=True)[:limite]]
    sources = [s for s in (source(r) for r in dict.fromkeys(refs)) if s]
    return sorted(sources, key=lambda s: s.date, reverse=True)[:limite]


def creer(*, reference, montant, motif, imputation, admin, telephone='', operateur='', restaurant_id=None,
          part_restaurant=0):
    """Valide et enregistre la demande (montant verrouillé), sans encore envoyer l'argent."""
    from core.models import RemboursementClient
    motif = (motif or '').strip()
    if len(motif) < 10:
        raise RemboursementImpossible('Indiquez le motif du remboursement (au moins 10 caractères).')
    try:
        montant = int(Decimal(str(montant)))
        part_restaurant = int(Decimal(str(part_restaurant or 0)))
    except Exception:
        raise RemboursementImpossible('Montant invalide.')
    if montant <= 0:
        raise RemboursementImpossible('Le montant doit être positif.')
    if imputation not in dict(RemboursementClient.IMPUTATION_CHOICES):
        raise RemboursementImpossible('Choisissez qui supporte le remboursement.')

    with transaction.atomic():
        src = source(reference, verrou=True)  # verrou : pas de dépassement concurrent
        if src is None:
            raise RemboursementImpossible('Paiement introuvable ou non payé.')
        if montant > src.restant:
            raise RemboursementImpossible(f'Montant trop élevé : il reste {src.restant} {src.devise} remboursables.')
        restos = {r.pk: r for r, _c in src.restaurants}
        restaurant = None
        if imputation == 'plateforme':
            part_restaurant = 0
        else:
            restaurant = restos.get(int(restaurant_id)) if str(restaurant_id or '').isdigit() else (
                next(iter(restos.values())) if len(restos) == 1 else None)
            if restaurant is None:
                raise RemboursementImpossible('Choisissez le restaurant à qui imputer le remboursement.')
            if imputation == 'restaurant':
                part_restaurant = montant
            elif not 0 < part_restaurant < montant:
                raise RemboursementImpossible('Pour un partage, la part du restaurant doit être entre 1 et le montant remboursé − 1.')
        mode = src.mode_prevu
        if mode == 'versement' and not telephone.strip():
            raise RemboursementImpossible('Indiquez le numéro Mobile Money du client.')
        return RemboursementClient.objects.create(
            objet=src.objet, reference_paiement=src.reference, agregateur_paiement=src.agregateur,
            montant_paye=src.montant_paye, client=src.client, montant=montant, devise=src.devise,
            telephone=telephone.strip()[:30], operateur=(operateur or src.operateur or '')[:30], motif=motif,
            imputation=imputation, restaurant=restaurant, part_restaurant=part_restaurant,
            mode=mode, statut='en_cours', cree_par=admin,
        )


def executer(remb):
    """Envoie l'argent. Met à jour le remboursement et le renvoie."""
    src = source(remb.reference_paiement)
    pays, ville = (src.pays_code, src.ville) if src else (routeur.PAYS_DEFAUT, '')
    if remb.mode == 'api':
        resultat, code = versements.verser(
            objet='remboursement', reference=remb.reference, montant=int(remb.montant), pays_code=pays, ville=ville,
            operateur=remb.operateur, telephone=remb.telephone, beneficiaire=str(remb.client or ''),
            motif=f'Remboursement {remb.reference_paiement}', agregateurs=[remb.agregateur_paiement],
            depot_reference=src.provider_reference if src else '',
        )
    else:
        operateur = routeur.OPERATEUR_PAR_MODE.get(remb.operateur, remb.operateur)
        resultat, code = versements.verser(
            objet='remboursement', reference=remb.reference, montant=int(remb.montant), pays_code=pays, ville=ville,
            operateur=operateur, telephone=remb.telephone, beneficiaire=str(remb.client or ''),
            motif=f'Remboursement {remb.reference_paiement}',
        )
    remb.agregateur = code or ''
    if resultat is None:
        remb.mode, remb.statut = 'manuel', 'a_traiter'
        remb.message = ("Aucun agrégateur disponible pour verser automatiquement : versez la somme à la main "
                        "puis confirmez avec la référence de l'opération.")
    elif resultat.statut == VERSE:
        remb.statut, remb.processed_at = 'rembourse', timezone.now()
        remb.message = f'Remboursé via {adaptateur(code).nom}.'
        transaction.on_commit(lambda: versements.notifier_client_rembourse(remb))
    elif resultat.statut == ECHEC:
        remb.statut, remb.processed_at = 'echoue', timezone.now()
        remb.message = f'Échec : {resultat.erreur}'[:300]
    else:
        remb.statut = 'en_cours'
        remb.message = ('Envoyé — confirmation automatique à venir.' if resultat.statut == EN_COURS else
                        "Réponse de l'agrégateur non reçue : vérification automatique en cours, ne relancez pas.")
    remb.provider_reference = (resultat.provider_reference if resultat else '') or ''
    remb.save(update_fields=['agregateur', 'mode', 'statut', 'message', 'processed_at', 'provider_reference'])
    return remb


def verifier(remb):
    """Relit tout de suite le statut chez l'agrégateur (bouton admin)."""
    from core.models import TentativePaiement
    tentative = (TentativePaiement.objects.filter(sens='retrait', objet='remboursement', reference=remb.reference,
                                                  statut='en_attente').order_by('-created_at').first())
    if tentative:
        versements.verifier_tentative_versement(tentative)
    remb.refresh_from_db()
    return remb


def marquer_rembourse_manuellement(remb, reference_operation):
    if remb.statut not in ('a_traiter', 'echoue'):
        raise RemboursementImpossible('Seul un remboursement à traiter ou échoué peut être confirmé à la main.')
    reference_operation = (reference_operation or '').strip()
    if len(reference_operation) < 4:
        raise RemboursementImpossible("Indiquez la référence de l'opération Mobile Money effectuée.")
    with transaction.atomic():
        src = source(remb.reference_paiement, verrou=True)
        if remb.statut == 'echoue' and src and int(remb.montant) > src.restant:
            raise RemboursementImpossible('Ce montant dépasse ce qui reste remboursable sur ce paiement.')
        remb.statut, remb.mode, remb.processed_at = 'rembourse', 'manuel', timezone.now()
        remb.reference_manuelle = reference_operation[:100]
        remb.message = 'Versé à la main par un administrateur.'
        remb.save(update_fields=['statut', 'mode', 'processed_at', 'reference_manuelle', 'message'])
    versements.notifier_client_rembourse(remb)
    return remb


def relancer(remb, admin):
    """Nouvelle tentative pour un remboursement échoué (nouvelle demande, mêmes paramètres)."""
    if remb.statut != 'echoue':
        raise RemboursementImpossible('Seul un remboursement échoué peut être relancé.')
    nouveau = creer(reference=remb.reference_paiement, montant=remb.montant, motif=remb.motif,
                    imputation=remb.imputation, admin=admin, telephone=remb.telephone, operateur=remb.operateur,
                    restaurant_id=remb.restaurant_id, part_restaurant=remb.part_restaurant)
    return executer(nouveau)


def part_restaurant_imputee(restaurant):
    """Total déduit du solde du restaurant (remboursements non échoués)."""
    from core.models import RemboursementClient
    total = (RemboursementClient.objects.filter(restaurant=restaurant, statut__in=RemboursementClient.STATUTS_ACTIFS)
             .aggregate(t=Sum('part_restaurant'))['t'])
    return int(total or 0)
