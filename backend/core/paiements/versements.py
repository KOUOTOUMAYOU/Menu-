"""Versements sortants : retraits des restaurants, paiements des livreurs.

Mêmes routes que l'encaissement mais dans le sens « retrait » (un versement
part du SOLDE détenu chez l'agrégateur). Règle d'or : on ne bascule vers un
autre agrégateur que si l'on est CERTAIN qu'aucun argent n'est parti (refus
explicite, solde insuffisant, connexion impossible). En cas de doute (délai
dépassé, 5xx, réponse perdue), on ne renvoie JAMAIS ailleurs : la tentative
reste « en attente », on alerte, et la vérification (webhook, commande
verifier_paiements) tranche — un double versement est irrécupérable.
"""
import logging
import time

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from . import alertes, routeur
from .base import ECHEC, EN_COURS, INCERTAIN, VERSE, DemandeVersement, ResultatVersement
from .registre import ADAPTATEURS, adaptateur

logger = logging.getLogger(__name__)

STATUT_JOURNAL = {VERSE: 'complete', EN_COURS: 'en_attente', INCERTAIN: 'en_attente', ECHEC: 'echec_lancement'}
PREFIXES = {'PAYOUT-': 'retrait_restaurant', 'PAYLIV-': 'paiement_livreur'}


def verser(*, objet, reference, montant, pays_code, ville, operateur, telephone, beneficiaire='', motif='',
           agregateurs=None, depot_reference=''):
    """Envoie le versement par le premier agrégateur de retrait disponible.

    `agregateurs` impose la liste (remboursement d'un dépôt chez l'agrégateur
    qui l'a encaissé) au lieu des routes « retrait ».
    Renvoie (ResultatVersement, code_agregateur), ou (None, None) si aucun
    agrégateur n'est disponible (le versement se fait alors à la main).
    """
    from core.models import TentativePaiement

    if agregateurs is not None:
        codes = [c for c in agregateurs if c in ADAPTATEURS and routeur.utilisable(c)[0]
                 and ADAPTATEURS[c].est_configure_pour(pays_code)]
    else:
        codes = routeur.candidats(pays_code, ville, operateur, sens='retrait')
    if not codes:
        return None, None
    devise = routeur.devise_du_pays(pays_code)
    codes = _par_solde(codes, montant, pays_code, devise, reference)
    base = settings.APP_BASE_URL.rstrip('/')
    echecs = []
    resultat, code = None, None
    for rang, code in enumerate(codes):
        ad = ADAPTATEURS[code]
        externe = ad.nouvelle_reference_externe(reference)
        # Journalisé AVANT l'appel : si le processus meurt pendant l'envoi,
        # la trace permet encore de retrouver le versement.
        tentative = TentativePaiement.objects.create(
            sens='retrait', reference=reference, objet=objet, agregateur=code, operateur=operateur or '',
            pays_code=pays_code, ville=(ville or '')[:100], montant=montant, devise=devise,
            statut='en_attente', reference_externe=externe, bascule=rang > 0,
        )
        demande = DemandeVersement(
            reference=reference, reference_externe=externe, montant=int(montant), devise=devise,
            pays_code=pays_code, operateur=operateur, telephone=telephone, beneficiaire=beneficiaire,
            motif=motif, url_notification=f'{base}/api/paiements/{code}/notify/', depot_reference=depot_reference,
        )
        debut = time.monotonic()
        try:
            resultat = ad.verser(demande)
        except Exception as exc:  # on ignore si la demande est partie : prudence
            logger.exception('Versement : exception dans l\'adaptateur %s (%s)', code, reference)
            resultat = ResultatVersement(INCERTAIN, erreur=f'Erreur interne ({type(exc).__name__})')
        tentative.statut = STATUT_JOURNAL[resultat.statut]
        tentative.provider_reference = (resultat.provider_reference or '')[:100]
        tentative.jeton_notification = (resultat.jeton_notification or '')[:255]
        tentative.erreur = (resultat.erreur or ('Réponse non reçue' if resultat.statut == INCERTAIN else ''))[:300]
        tentative.duree_ms = int((time.monotonic() - debut) * 1000)
        tentative.save(update_fields=['statut', 'provider_reference', 'jeton_notification', 'erreur', 'duree_ms'])

        if resultat.statut != ECHEC:
            oublier_solde(code)  # le solde a (peut-être) bougé
        if resultat.statut in (VERSE, EN_COURS):
            if echecs:
                _alerter_bascule(echecs, ad.nom, reference, montant, devise, pays_code, operateur)
            return resultat, code
        if resultat.statut == INCERTAIN:
            alertes.alerter(
                titre=f'Versement incertain via {ad.nom} — {reference}',
                message=("L'agrégateur n'a pas répondu clairement : le versement est peut-être parti. "
                         "Il n'est PAS renvoyé ailleurs ; la vérification automatique va trancher. "
                         "Ne le relancez pas à la main avant d'avoir consulté le tableau de bord de l'agrégateur."),
                niveau='critique',
                details={'reference': reference, 'agregateur': ad.nom, 'montant': f'{montant} {devise}',
                         'beneficiaire': beneficiaire, 'reference_externe': externe, 'erreur': resultat.erreur},
                cle_anti_rafale=f'versement-incertain:{reference}',
            )
            return resultat, code
        echecs.append((ad.nom, resultat.erreur))
        if not resultat.basculer:
            return resultat, code  # numéro invalide… : un autre agrégateur refuserait aussi

    alertes.alerter(
        titre=f'Versement impossible — {reference}',
        message="Tous les agrégateurs de retrait ont refusé ce versement (aucun argent n'est parti).",
        niveau='critique',
        details={'reference': reference, 'montant': f'{montant} {devise}', 'beneficiaire': beneficiaire,
                 'pays': pays_code, 'operateur': operateur, **{f'erreur_{n}': e for n, e in echecs}},
        cle_anti_rafale=f'versement-impossible:{reference}',
    )
    return resultat, None


def _par_solde(codes, montant, pays_code, devise, reference):
    """Agrégateurs dont le solde CONNU ne couvre pas le montant : essayés en
    dernier (le solde en cache peut dater de 2 min, on ne les exclut pas).
    Solde inconnu (non exposé, injoignable) : ordre de l'admin conservé."""
    suffisants, insuffisants = [], []
    for code in codes:
        solde = solde_disponible(code, pays_code, devise)
        (insuffisants if solde is not None and solde < montant else suffisants).append((code, solde))
    for code, solde in insuffisants:
        alerter_solde_bas(code, pays_code, solde, devise, besoin=montant, reference=reference)
    return [c for c, _ in suffisants] + [c for c, _ in insuffisants]


def alerter_solde_bas(code, pays_code, solde, devise, *, besoin, reference=''):
    nom = ADAPTATEURS[code].nom
    alertes.alerter(
        titre=f'Solde {nom} insuffisant pour les retraits ({pays_code})',
        message=(f"Le solde {nom} ({solde} {devise}) ne couvre pas {besoin} {devise}. "
                 "Les versements passent par l'agrégateur de secours : rechargez ce compte "
                 "ou faites-y passer davantage d'encaissements."),
        niveau='avertissement',
        details={'agregateur': nom, 'pays': pays_code, 'solde': f'{solde} {devise}', 'besoin': f'{besoin} {devise}',
                 **({'reference': reference} if reference else {})},
        cle_anti_rafale=f'solde-bas:{code}:{pays_code}',
    )


def _alerter_bascule(echecs, nom_secours, reference, montant, devise, pays_code, operateur):
    alertes.alerter(
        titre=f'Versement basculé sur {nom_secours} — {reference}',
        message="L'agrégateur de retrait principal a refusé le versement (aucun argent parti) : il est passé par le secours.",
        niveau='avertissement',
        details={'reference': reference, 'montant': f'{montant} {devise}', 'pays': pays_code,
                 'operateur': operateur, 'secours': nom_secours, **{f'erreur_{n}': e for n, e in echecs}},
        cle_anti_rafale=f'versement-bascule:{pays_code}:{operateur}',
    )


# ─── Objet métier derrière une référence ─────────────────────
def _objet(reference, verrou=False):
    from core.models import RemboursementClient, RetraitFonds
    from core.models_livraison import PaiementLivreur
    modeles = {'PAYOUT-': RetraitFonds, 'PAYLIV-': PaiementLivreur, 'REMB-': RemboursementClient}
    for prefixe, modele in modeles.items():
        if reference.startswith(prefixe):
            qs = modele.objects.select_for_update() if verrou else modele.objects
            return qs.filter(pk=reference[len(prefixe):] if reference[len(prefixe):].isdigit() else None).first()
    return None


def _demande_pour(tentative):
    """Reconstruit la demande d'origine (renvoi idempotent si la réponse s'est perdue)."""
    obj = _objet(tentative.reference)
    if obj is None:
        return None
    telephone = getattr(obj, 'numero_compte', None) or getattr(obj, 'numero', '') or getattr(obj, 'telephone', '')
    return DemandeVersement(
        reference=tentative.reference, reference_externe=tentative.reference_externe,
        montant=int(tentative.montant), devise=tentative.devise, pays_code=tentative.pays_code,
        operateur=tentative.operateur, telephone=telephone,
        url_notification=f'{settings.APP_BASE_URL.rstrip("/")}/api/paiements/{tentative.agregateur}/notify/',
    )


def agregateurs_sans_verification():
    return [code for code, ad in ADAPTATEURS.items() if not ad.versements_verifiables]


def cloturer_versements_manuels(reference):
    """L'admin a confirmé à la main un versement qu'aucune API ne peut
    vérifier (CamerPay) : sa tentative quitte « en attente » (fin des alertes)."""
    from core.models import TentativePaiement
    TentativePaiement.objects.filter(
        sens='retrait', reference=reference, statut='en_attente', agregateur__in=agregateurs_sans_verification(),
    ).update(statut='complete', updated_at=timezone.now())


def verifier_tentative_versement(tentative):
    """Relit le statut d'un versement en attente et l'applique s'il est définitif."""
    ad = adaptateur(tentative.agregateur)
    if not ad or not ad.implemente or not ad.versements_verifiables:
        return None
    try:
        resultat = ad.verifier_versement(tentative, _demande_pour(tentative))
    except Exception:
        logger.exception('Versement : vérification impossible (%s)', tentative.reference)
        resultat = None
    tentative.derniere_verification = timezone.now()
    champs = ['derniere_verification']
    if resultat and resultat.provider_reference and not tentative.provider_reference:
        tentative.provider_reference = resultat.provider_reference[:100]
        champs.append('provider_reference')
    tentative.save(update_fields=champs)
    if not resultat or resultat.statut not in (VERSE, ECHEC):
        return None
    appliquer(tentative, resultat)
    return resultat.statut


def appliquer(tentative, resultat):
    """Statut définitif → journal + retrait / paiement livreur. Idempotent."""
    from core.models import TentativePaiement
    with transaction.atomic():
        t = TentativePaiement.objects.select_for_update().get(pk=tentative.pk)
        if t.statut in ('complete', 'echouee'):
            return
        t.statut = 'complete' if resultat.statut == VERSE else 'echouee'
        if resultat.erreur:
            t.erreur = resultat.erreur[:300]
        t.save(update_fields=['statut', 'erreur', 'updated_at'])
        obj = _objet(t.reference, verrou=True)
        if t.objet == 'remboursement':
            if obj is not None and obj.statut not in ('rembourse', 'echoue'):
                _appliquer_remboursement(obj, t, resultat)
            return
        if obj is None or obj.statut in ('paye', 'refuse'):
            return
        if resultat.statut == VERSE:
            obj.statut = 'paye'
            obj.processed_at = timezone.now()
            obj.payout_message = f'Versé via {ADAPTATEURS[t.agregateur].nom}.'[:250]
        elif t.objet == 'paiement_livreur':
            obj.statut = 'refuse'  # le solde du livreur est reconstitué
            obj.processed_at = timezone.now()
            obj.payout_message = f'Versement échoué : {resultat.erreur}'[:250]
        else:
            obj.statut = 'en_attente'  # l'admin peut relancer (nouvel agrégateur possible)
            obj.payout_message = f'Versement échoué : {resultat.erreur} — à relancer.'[:250]
        obj.save(update_fields=['statut', 'processed_at', 'payout_message'])
    if resultat.statut == ECHEC:
        alertes.alerter(
            titre=f'Versement échoué — {t.reference}',
            message="L'agrégateur a confirmé l'échec du versement : aucun argent n'est parti.",
            niveau='avertissement',
            details={'reference': t.reference, 'agregateur': t.agregateur, 'montant': f'{int(t.montant)} {t.devise}',
                     'erreur': resultat.erreur},
            cle_anti_rafale=f'versement-echoue:{t.reference}',
        )
    elif t.objet == 'paiement_livreur':
        _notifier_livreur(obj)


def _appliquer_remboursement(remb, tentative, resultat):
    remb.agregateur = tentative.agregateur
    remb.provider_reference = remb.provider_reference or tentative.provider_reference
    remb.processed_at = timezone.now()
    if resultat.statut == VERSE:
        remb.statut = 'rembourse'
        remb.message = f'Remboursé via {ADAPTATEURS[tentative.agregateur].nom}.'
        transaction.on_commit(lambda: notifier_client_rembourse(remb))
    else:
        remb.statut = 'echoue'
        remb.message = f'Échec : {resultat.erreur}'[:300]
    remb.save(update_fields=['statut', 'message', 'processed_at', 'agregateur', 'provider_reference'])


def notifier_client_rembourse(remb):
    if not remb.client_id:
        return
    try:
        from core.push import envoyer_push
        envoyer_push([remb.client], 'Remboursement effectué',
                     f'{int(remb.montant)} F ont été remboursés sur votre compte Mobile Money.',
                     data={'type': 'remboursement', 'remboursement_id': remb.pk})
    except Exception:
        pass


def _notifier_livreur(paiement):
    try:
        from core.push import envoyer_push
        envoyer_push([paiement.livreur], 'Paiement reçu',
                     f'{int(paiement.montant)} F ont été versés sur votre compte Mobile Money.',
                     data={'type': 'paiement', 'paiement_id': paiement.pk})
    except Exception:
        pass


# ─── Trésorerie de retrait (page admin des retraits) ─────────
DUREE_CACHE_SOLDES_S = 120


def soldes_agregateur(code):
    """Soldes d'un agrégateur, mis en cache 2 min : [{'pays', 'montant', 'devise'}]
    ou {'erreur': …} s'il est injoignable."""
    from django.core.cache import cache
    cle = f'paiement:soldes:{code}'
    lignes = cache.get(cle)
    if lignes is None:
        try:
            lignes = ADAPTATEURS[code].soldes()
        except Exception as exc:
            logger.warning('Soldes %s indisponibles : %s', code, exc)
            lignes = {'erreur': str(exc)[:120] or 'injoignable'}
        cache.set(cle, lignes, DUREE_CACHE_SOLDES_S)
    return lignes


def oublier_solde(code):
    from django.core.cache import cache
    cache.delete(f'paiement:soldes:{code}')


def solde_disponible(code, pays_code, devise):
    """Solde connu de l'agrégateur pour ce pays et cette devise, sinon None."""
    lignes = soldes_agregateur(code)
    if not isinstance(lignes, list):
        return None
    montants = [s['montant'] for s in lignes
                if s.get('pays') == pays_code and (s.get('devise') or devise) == devise and s.get('montant') is not None]
    return sum(montants) if montants else None


def tresorerie():
    """Par pays : retraits restant à verser face aux soldes des agrégateurs qui
    y versent (routes « retrait »). Les soldes sont mis en cache 2 min : la page
    n'interroge pas les agrégateurs à chaque affichage.

    [{'pays', 'a_verser', 'disponible', 'insuffisant', 'soldes': [{'agregateur', 'montant', 'devise', 'erreur'}]}]"""
    from core.models import RetraitFonds
    cfg = routeur.config()
    agregateurs_par_pays = {}
    for pays, _ville, _op, code, _prio, sens in cfg['routes']:
        if sens == 'retrait' and routeur.utilisable(code, cfg)[0]:
            agregateurs_par_pays.setdefault(pays, set()).add(code)

    a_verser = {}
    for retrait in RetraitFonds.objects.filter(statut__in=('en_attente', 'approuve')).select_related('restaurant'):
        pays = routeur.pays_code_de(retrait.restaurant.pays)
        a_verser[pays] = a_verser.get(pays, 0) + int(retrait.montant)

    soldes = {code: soldes_agregateur(code)
              for code in sorted(set().union(*agregateurs_par_pays.values()) if agregateurs_par_pays else ())}

    resultat = []
    for pays in sorted(set(agregateurs_par_pays) | set(a_verser)):
        lignes = []
        for code in sorted(agregateurs_par_pays.get(pays, ())):
            nom = ADAPTATEURS[code].nom
            donnees = soldes.get(code)
            if isinstance(donnees, dict):
                lignes.append({'agregateur': nom, 'montant': None, 'devise': '', 'erreur': donnees['erreur']})
                continue
            du_pays = [s for s in donnees or [] if s['pays'] == pays]
            if not du_pays:
                lignes.append({'agregateur': nom, 'montant': None, 'devise': '', 'erreur': 'solde non communiqué'})
            for s in du_pays:
                lignes.append({'agregateur': nom, 'montant': s['montant'], 'devise': s['devise'], 'erreur': ''})
        disponible = sum(l['montant'] for l in lignes if l['montant'] is not None)
        connu = any(l['montant'] is not None for l in lignes)
        resultat.append({
            'pays': pays, 'a_verser': a_verser.get(pays, 0), 'disponible': disponible if connu else None,
            'insuffisant': connu and disponible < a_verser.get(pays, 0), 'soldes': lignes,
        })
    return resultat
