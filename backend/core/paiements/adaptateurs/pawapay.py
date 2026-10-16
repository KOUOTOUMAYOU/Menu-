"""Adaptateur PawaPay — Merchant API v2 (docs.pawapay.io/v2).

  POST /v2/deposits              dépôt : demande de code PIN sur le téléphone
  GET  /v2/deposits/{depositId}  FOUND + data.status / NOT_FOUND
  POST /v2/paymentpage           page de paiement PawaPay (sans numéro exploitable)
  POST /v2/payouts               versement (retraits restaurants / livreurs)
  GET  /v2/payouts/{payoutId}
  GET  /v2/wallet-balances       soldes (test de connexion)
  Callbacks (POST JSON, URL configurée dans le tableau de bord PawaPay) :
  depositId ou payoutId + statut final.

Principes de la doc appliqués :
- l'identifiant (UUID v4) est créé et journalisé AVANT l'appel ; en cas de
  réponse perdue, GET …/{id} tranche : NOT_FOUND = jamais arrivé chez PawaPay ;
- un callback ne fait jamais foi : on relit le statut via l'API (la signature
  RFC 9421 optionnelle n'est donc pas nécessaire pour la sécurité) ;
- statuts traités défensivement : seuls COMPLETED et FAILED sont définitifs.
"""
import json
import logging
import re
import time
import uuid

import requests as http
from django.conf import settings
from django.utils import timezone

from ..base import (
    COMPLETE, ECHEC, ECHOUEE, EN_COURS, FLUX_PUSH, FLUX_REDIRECTION, INCERTAIN, VERSE,
    Adaptateur, DemandePaiement, DemandeVersement, EvenementPaiement, NotificationVersement,
    ResultatLancement, ResultatVersement, WebhookInvalide, demande_peut_etre_partie,
)

logger = logging.getLogger(__name__)

URL_BAC_A_SABLE = 'https://api.sandbox.pawapay.io'
URL_PRODUCTION = 'https://api.pawapay.io'
DELAIS = (5, 25)

# Pays (ISO2 interne) → (ISO3 PawaPay, indicatif, {opérateur interne: provider})
# Source : docs.pawapay.io/v2/docs/providers. Orange Burkina (PREAUTH : code
# OTP préalable) n'est pas proposé : le parcours de l'app ne le gère pas.
PAYS = {
    'CM': ('CMR', '237', {'mtn_momo': 'MTN_MOMO_CMR', 'orange_money': 'ORANGE_CMR'}),
    'CI': ('CIV', '225', {'mtn_momo': 'MTN_MOMO_CIV', 'orange_money': 'ORANGE_CIV', 'wave': 'WAVE_CIV'}),
    'SN': ('SEN', '221', {'orange_money': 'ORANGE_SEN', 'free_money': 'FREE_SEN', 'wave': 'WAVE_SEN'}),
    'BJ': ('BEN', '229', {'mtn_momo': 'MTN_MOMO_BEN', 'moov_money': 'MOOV_BEN'}),
    'BF': ('BFA', '226', {'moov_money': 'MOOV_BFA'}),
    'CD': ('COD', '243', {'mpesa': 'VODACOM_MPESA_COD', 'airtel_money': 'AIRTEL_COD', 'orange_money': 'ORANGE_COD'}),
    'GA': ('GAB', '241', {'airtel_money': 'AIRTEL_GAB'}),
    'CG': ('COG', '242', {'airtel_money': 'AIRTEL_COG', 'mtn_momo': 'MTN_MOMO_COG'}),
    'GH': ('GHA', '233', {'mtn_momo': 'MTN_MOMO_GHA', 'airteltigo': 'AIRTELTIGO_GHA', 'vodafone': 'VODAFONE_GHA'}),
    'KE': ('KEN', '254', {'mpesa': 'MPESA_KEN'}),
    'RW': ('RWA', '250', {'mtn_momo': 'MTN_MOMO_RWA', 'airtel_money': 'AIRTEL_RWA'}),
    'UG': ('UGA', '256', {'mtn_momo': 'MTN_MOMO_UGA', 'airtel_money': 'AIRTEL_OAPI_UGA'}),
    'ZM': ('ZMB', '260', {'mtn_momo': 'MTN_MOMO_ZMB', 'airtel_money': 'AIRTEL_OAPI_ZMB', 'zamtel': 'ZAMTEL_ZMB'}),
    'NG': ('NGA', '234', {'mtn_momo': 'MTN_MOMO_NGA', 'airtel_money': 'AIRTEL_NGA'}),
    'TZ': ('TZA', '255', {'airtel_money': 'AIRTEL_TZA', 'vodacom': 'VODACOM_TZA', 'tigo': 'TIGO_TZA', 'halotel': 'HALOTEL_TZA'}),
    'MW': ('MWI', '265', {'airtel_money': 'AIRTEL_MWI', 'tnm': 'TNM_MWI'}),
    'SL': ('SLE', '232', {'orange_money': 'ORANGE_SLE'}),
}
REDIRECTION = {'WAVE_CIV', 'WAVE_SEN'}  # REDIRECT_AUTH : l'app Wave valide le paiement
# Pays où le zéro initial fait partie du numéro national (Côte d'Ivoire : 10 chiffres)
ZERO_SIGNIFICATIF = {'CI'}
USSD = {'MTN_MOMO_CMR': '*126#', 'ORANGE_CMR': '#150*50#'}

# Refus à l'initiation qu'un autre agrégateur ne corrigerait pas
REFUS_DEMANDE = {'INVALID_PHONE_NUMBER', 'INVALID_AMOUNT', 'AMOUNT_OUT_OF_BOUNDS', 'INVALID_CURRENCY',
                 'INVALID_PROVIDER', 'INVALID_PARAMETER', 'MISSING_PARAMETER', 'UNSUPPORTED_PARAMETER', 'INVALID_INPUT'}
NUMERO_FAUX = {'INVALID_PHONE_NUMBER', 'RECIPIENT_NOT_FOUND'}


class ErreurPawaPay(Exception):
    def __init__(self, message, envoye=True):
        super().__init__(message)
        self.envoye = envoye


def url_api():
    return (getattr(settings, 'PAWAPAY_BASE_URL', '') or URL_BAC_A_SABLE).rstrip('/')


def msisdn(numero, pays_code):
    """Format MSISDN de la doc : chiffres seuls, indicatif obligatoire, sans « + » ni 0 initial."""
    conf = PAYS.get(pays_code)
    chiffres = re.sub(r'\D', '', numero or '')
    if chiffres.startswith('00'):
        chiffres = chiffres[2:]
    if not conf or not chiffres:
        return ''
    indicatif = conf[1]
    if not chiffres.startswith(indicatif) or len(chiffres) <= 9:
        national = chiffres if pays_code in ZERO_SIGNIFICATIF else chiffres.lstrip('0')
        chiffres = indicatif + national
    return chiffres if 10 <= len(chiffres) <= 15 else ''


def message_client(reference):
    """customerMessage : 4 à 22 caractères, lettres / chiffres / espaces."""
    texte = ' '.join(re.sub(r'[^A-Za-z0-9 ]', ' ', f'MENU {reference}').split())
    return texte[:22].strip() or 'MENU'


def _appel(methode, chemin, corps=None):
    jeton = getattr(settings, 'PAWAPAY_API_TOKEN', '')
    entetes = {'Authorization': f'Bearer {jeton}', 'Content-Type': 'application/json', 'Accept': 'application/json'}
    try:
        resp = http.request(methode, f'{url_api()}{chemin}', json=corps, headers=entetes, timeout=DELAIS)
    except http.Timeout as exc:
        raise ErreurPawaPay('PawaPay ne répond pas (délai dépassé).', envoye=demande_peut_etre_partie(exc))
    except http.RequestException as exc:
        raise ErreurPawaPay(f'PawaPay injoignable ({type(exc).__name__}).', envoye=demande_peut_etre_partie(exc))
    if resp.status_code >= 500:
        raise ErreurPawaPay(f'PawaPay indisponible (HTTP {resp.status_code}).')
    try:
        donnees = resp.json()
    except ValueError:
        raise ErreurPawaPay(f'Réponse PawaPay illisible (HTTP {resp.status_code}).')
    return resp.status_code, donnees


def _motif(donnees):
    raison = (donnees or {}).get('failureReason') or {}
    return str(raison.get('failureCode') or ''), str(raison.get('failureMessage') or '')


def _rechercher(type_, identifiant):
    """GET /v2/{deposits|payouts}/{id} → ('FOUND', data) / ('NOT_FOUND', None) ; lève si injoignable."""
    statut, donnees = _appel('GET', f'/v2/{type_}/{identifiant}')
    if statut in (401, 403):
        raise ErreurPawaPay(f'PawaPay refuse le jeton API (HTTP {statut}).')
    etat = str((donnees or {}).get('status') or '')
    if etat == 'NOT_FOUND' or statut == 404:
        return 'NOT_FOUND', None
    if etat == 'FOUND' and isinstance(donnees.get('data'), dict):
        return 'FOUND', donnees['data']
    raise ErreurPawaPay(f'Réponse PawaPay inattendue ({etat or statut}).')


def _montant(data):
    try:
        return str(int(float(data.get('amount'))))
    except (TypeError, ValueError):
        return None


class PawaPay(Adaptateur):
    code = 'pawapay'
    nom = 'PawaPay'
    flux = FLUX_PUSH
    couverture = {pays: set(conf[2]) for pays, conf in PAYS.items()}
    variables_env = ('PAWAPAY_API_TOKEN',)

    def nouvelle_reference_externe(self, reference):
        return str(uuid.uuid4())  # depositId / payoutId : UUID v4 (doc)

    def est_configure_pour(self, pays_code):
        return pays_code in PAYS and self.est_configure()

    def environnement(self):
        if not self.est_configure():
            return ''
        return 'Bac à sable' if 'sandbox' in url_api() else 'Production'

    def soldes(self):
        statut, donnees = _appel('GET', '/v2/wallet-balances')
        if statut >= 400:
            raise ErreurPawaPay(f'Soldes PawaPay indisponibles (HTTP {statut}).')
        iso2 = {conf[0]: pays for pays, conf in PAYS.items()}
        lignes = donnees.get('balances') if isinstance(donnees, dict) else donnees
        return [{'pays': iso2.get(str(l.get('country')), str(l.get('country'))),
                 'montant': int(float(l.get('balance') or 0)), 'devise': str(l.get('currency') or '')}
                for l in (lignes or []) if isinstance(l, dict)]

    def tester_connexion(self):
        if not self.est_configure():
            return [('', False, 'PAWAPAY_API_TOKEN manquant dans le .env.')]
        try:
            statut, donnees = _appel('GET', '/v2/wallet-balances')
        except ErreurPawaPay as exc:
            return [('', False, str(exc))]
        if statut in (401, 403):
            return [('', False, f'Jeton API refusé (HTTP {statut}) : vérifiez PAWAPAY_API_TOKEN et '
                                f'{"le bac à sable" if "sandbox" in url_api() else "la production"}.')]
        soldes = donnees.get('balances') if isinstance(donnees, dict) else donnees
        lignes = [f'{s.get("country")} {s.get("balance")} {s.get("currency")}'
                  for s in (soldes or []) if isinstance(s, dict)]
        return [('', True, 'Connexion OK' + (f' · soldes : {", ".join(lignes[:6])}' if lignes else '') + '.')]

    # ─── Encaissement ───
    def lancer(self, demande: DemandePaiement) -> ResultatLancement:
        conf = PAYS.get(demande.pays_code)
        if not conf or not self.est_configure():
            return ResultatLancement(ok=False, erreur=f'PawaPay non configuré pour {demande.pays_code}.', panne_agregateur=True)
        provider = conf[2].get(demande.operateur, '')
        if demande.operateur and not provider:
            return ResultatLancement(ok=False, erreur='PawaPay ne propose pas cet opérateur dans ce pays.', panne_agregateur=True)
        depot_id = str(uuid.uuid4())
        telephone = msisdn(demande.telephone, demande.pays_code)
        if not (telephone and provider):
            return self._page_de_paiement(demande, depot_id, conf)

        corps = {
            'depositId': depot_id, 'amount': str(int(demande.montant)), 'currency': demande.devise,
            'payer': {'type': 'MMO', 'accountDetails': {'phoneNumber': telephone, 'provider': provider}},
            'clientReferenceId': demande.reference, 'customerMessage': message_client(demande.reference),
        }
        if provider in REDIRECTION:
            corps['successfulUrl'] = demande.url_retour
            corps['failedUrl'] = demande.url_retour.replace('/payment/success/', '/payment/failed/')
        try:
            statut, donnees = _appel('POST', '/v2/deposits', corps)
        except ErreurPawaPay as exc:
            if not exc.envoye:
                return ResultatLancement(ok=False, erreur=str(exc), panne_agregateur=True)
            # Réponse perdue : la doc recommande de demander le statut par depositId.
            return self._apres_reponse_perdue(depot_id, provider, exc)
        return self._lire_lancement(statut, donnees, depot_id, provider)

    def _lire_lancement(self, statut, donnees, depot_id, provider):
        etat = str(donnees.get('status') or '') if isinstance(donnees, dict) else ''
        if statut in (401, 403):
            code, message = _motif(donnees)
            return ResultatLancement(ok=False, erreur=f'PawaPay refuse la demande ({code or statut}) {message}'[:300],
                                     panne_agregateur=True)
        if etat in ('ACCEPTED', 'DUPLICATE_IGNORED'):
            return self._accepte(depot_id, provider, donnees.get('nextStep'))
        code, message = _motif(donnees)
        erreur = f'PawaPay {code} {message}'.strip()[:300]
        logger.warning('PawaPay : dépôt %s refusé — %s', depot_id, erreur)
        return ResultatLancement(ok=False, erreur=erreur or 'PawaPay : demande refusée.',
                                 panne_agregateur=code not in REFUS_DEMANDE)

    def _apres_reponse_perdue(self, depot_id, provider, exc):
        try:
            trouve, data = _rechercher('deposits', depot_id)
        except ErreurPawaPay:
            return ResultatLancement(ok=False, erreur=str(exc), panne_agregateur=True)
        if trouve == 'FOUND' and str(data.get('status')) != 'FAILED':
            return self._accepte(depot_id, provider, data.get('nextStep'))
        return ResultatLancement(ok=False, erreur=str(exc), panne_agregateur=True)

    def _accepte(self, depot_id, provider, etape):
        if provider in REDIRECTION or etape in ('GET_AUTH_URL', 'REDIRECT_TO_AUTH_URL'):
            url = self._url_autorisation(depot_id)
            if url:
                return ResultatLancement(ok=True, provider_reference=depot_id, payment_url=url,
                                         flux=FLUX_REDIRECTION, reference_externe=depot_id)
            return ResultatLancement(ok=True, provider_reference=depot_id, flux=FLUX_PUSH, reference_externe=depot_id,
                                     message='Ouvrez votre application Wave pour valider le paiement.')
        ussd = USSD.get(provider)
        message = 'Validez le paiement sur votre téléphone avec votre code secret Mobile Money.'
        if ussd:
            message += f' Pas de demande ? Composez {ussd}.'
        return ResultatLancement(ok=True, provider_reference=depot_id, flux=FLUX_PUSH, message=message,
                                 reference_externe=depot_id)

    def _url_autorisation(self, depot_id, essais=4):
        """Wave : l'URL d'autorisation arrive après l'initiation (nextStep GET_AUTH_URL) — on interroge brièvement."""
        for essai in range(essais):
            try:
                trouve, data = _rechercher('deposits', depot_id)
            except ErreurPawaPay:
                data = None
            url = (data or {}).get('authorizationUrl') or ''
            if url.startswith('https://'):
                return url
            if essai < essais - 1:
                time.sleep(1)  # ≈ 3 s au plus : le client attend sur l'écran de paiement
        return ''

    def _page_de_paiement(self, demande, depot_id, conf):
        """Pas de numéro exploitable : page de paiement PawaPay (le client y saisit son numéro)."""
        corps = {
            'depositId': depot_id, 'returnUrl': demande.url_retour,
            'customerMessage': message_client(demande.reference),
            'amountDetails': {'amount': str(int(demande.montant)), 'currency': demande.devise},
            'language': 'FR', 'country': conf[0], 'reason': (demande.description or 'Commande MENU')[:50],
        }
        try:
            statut, donnees = _appel('POST', '/v2/paymentpage', corps)
        except ErreurPawaPay as exc:
            return ResultatLancement(ok=False, erreur=str(exc), panne_agregateur=True)
        url = str(donnees.get('redirectUrl') or '') if isinstance(donnees, dict) else ''
        if statut < 400 and url.startswith('https://'):
            return ResultatLancement(ok=True, provider_reference=depot_id, payment_url=url, flux=FLUX_REDIRECTION,
                                     reference_externe=depot_id)
        code, message = _motif(donnees if isinstance(donnees, dict) else {})
        return ResultatLancement(ok=False, erreur=f'PawaPay (page de paiement) {code} {message}'.strip()[:300],
                                 panne_agregateur=code not in REFUS_DEMANDE)

    # ─── Callbacks ───
    def lire_webhook(self, request) -> EvenementPaiement:
        from core.models import TentativePaiement

        try:
            corps = json.loads(request.body.decode('utf-8') or '{}')
        except (ValueError, UnicodeDecodeError):
            raise WebhookInvalide('JSON invalide', 400)
        if not isinstance(corps, dict):
            raise WebhookInvalide('Corps invalide', 400)
        depot = str(corps.get('depositId') or '')
        versement = str(corps.get('payoutId') or corps.get('refundId') or '')  # remboursement = versement sortant
        identifiant = versement or depot
        if not re.fullmatch(r'[0-9a-fA-F-]{36}', identifiant):
            raise WebhookInvalide('depositId / payoutId manquant', 400)

        tentative = TentativePaiement.objects.filter(agregateur=self.code, provider_reference=identifiant).first()
        if not tentative:
            # Inconnu (autre système, ou forgé) : 200 pour ne pas être relancé, sans rien appliquer.
            logger.warning('PawaPay : callback pour un identifiant inconnu %s (%s).', identifiant, corps.get('status'))
            raise WebhookInvalide('OK', 200)
        if versement:
            if tentative.sens != 'retrait':
                raise WebhookInvalide('Type de callback incohérent', 400)
            raise NotificationVersement(tentative)  # statut relu via GET /v2/payouts/{id}
        if tentative.sens != 'encaissement':
            raise WebhookInvalide('Type de callback incohérent', 400)
        # Le contenu du callback ne fait pas foi : statut relu chez PawaPay.
        evenement = self.verifier(identifiant, tentative.reference)
        if evenement is None:
            raise WebhookInvalide('Statut PawaPay momentanément indisponible', 503)
        return evenement

    def verifier(self, provider_reference, reference=''):
        if not provider_reference or not self.est_configure():
            return None
        try:
            trouve, data = _rechercher('deposits', provider_reference)
        except ErreurPawaPay as exc:
            logger.warning('PawaPay : statut indisponible pour %s — %s', provider_reference, exc)
            return None
        if trouve == 'NOT_FOUND':
            return self._jamais_arrive(provider_reference, reference)
        ref_client = str(data.get('clientReferenceId') or '')
        if reference and ref_client and ref_client != reference:
            logger.error('PawaPay : le dépôt %s appartient à %s, pas à %s.', provider_reference, ref_client, reference)
            return None
        etat = str(data.get('status') or '')
        statut = {'COMPLETED': COMPLETE, 'FAILED': ECHOUEE}.get(etat)
        return EvenementPaiement(reference=reference or ref_client, provider_reference=provider_reference,
                                 statut=statut, montant=_montant(data) if statut == COMPLETE else None,
                                 devise=str(data.get('currency') or '') or None,
                                 brut={'status': etat, 'failure': _motif(data)[0]})

    def _jamais_arrive(self, provider_reference, reference):
        """NOT_FOUND : la demande n'a jamais atteint PawaPay (doc) — échec sûr une fois le délai passé."""
        from datetime import timedelta
        from core.models import TentativePaiement
        tentative = TentativePaiement.objects.filter(agregateur=self.code, provider_reference=provider_reference).first()
        if tentative and tentative.created_at < timezone.now() - timedelta(minutes=5):
            return EvenementPaiement(reference=reference or tentative.reference, provider_reference=provider_reference,
                                     statut=ECHOUEE, brut={'status': 'NOT_FOUND'})
        return None

    # ─── Versements ───
    retraits = True

    def verser(self, demande: DemandeVersement) -> ResultatVersement:
        if demande.depot_reference:
            return self._rembourser(demande)
        conf = PAYS.get(demande.pays_code)
        if not conf:
            return ResultatVersement(ECHEC, erreur=f'PawaPay ne verse pas dans ce pays ({demande.pays_code}).')
        provider = conf[2].get(demande.operateur, '')
        telephone = msisdn(demande.telephone, demande.pays_code)
        if not provider:
            return ResultatVersement(ECHEC, erreur='PawaPay ne verse pas vers cet opérateur dans ce pays.')
        if not telephone:
            return ResultatVersement(ECHEC, erreur='Numéro Mobile Money du bénéficiaire invalide.', basculer=False)
        corps = {
            'payoutId': demande.reference_externe, 'amount': str(int(demande.montant)), 'currency': demande.devise,
            'recipient': {'type': 'MMO', 'accountDetails': {'phoneNumber': telephone, 'provider': provider}},
            'clientReferenceId': demande.reference, 'customerMessage': message_client(demande.reference),
        }
        try:
            statut, donnees = _appel('POST', '/v2/payouts', corps)
        except ErreurPawaPay as exc:
            if not exc.envoye:
                return ResultatVersement(ECHEC, erreur=str(exc))
            # Réponse perdue : on demande le statut par payoutId. Un NOT_FOUND
            # immédiat peut être une requête encore en route : il ne vaut échec
            # qu'après 5 minutes (vérification planifiée) — d'ici là, INCERTAIN.
            resultat = self._statut_versement(demande.reference_externe, cree_le=timezone.now())
            return resultat or ResultatVersement(INCERTAIN, erreur=str(exc))
        etat = str(donnees.get('status') or '') if isinstance(donnees, dict) else ''
        if etat in ('ACCEPTED', 'ENQUEUED'):
            return ResultatVersement(EN_COURS, provider_reference=demande.reference_externe)
        if etat == 'DUPLICATE_IGNORED':
            return ResultatVersement(INCERTAIN, provider_reference=demande.reference_externe,
                                     erreur='PawaPay : versement déjà enregistré.')
        code, message = _motif(donnees if isinstance(donnees, dict) else {})
        if statut in (401, 403) and not code:
            code = f'HTTP {statut}'
        # REJECTED : rien n'est parti. Un numéro faux échouerait partout.
        return ResultatVersement(ECHEC, erreur=f'PawaPay {code} {message}'.strip()[:300],
                                 basculer=code not in NUMERO_FAUX)

    def _rembourser(self, demande):
        """Remboursement d'un dépôt PawaPay (POST /v2/refunds) : l'argent retourne
        au numéro qui a payé ; total ou partiel (montant précisé)."""
        corps = {
            'refundId': demande.reference_externe, 'depositId': demande.depot_reference,
            'amount': str(int(demande.montant)), 'currency': demande.devise,
            'clientReferenceId': demande.reference,
        }
        try:
            statut, donnees = _appel('POST', '/v2/refunds', corps)
        except ErreurPawaPay as exc:
            if not exc.envoye:
                return ResultatVersement(ECHEC, erreur=str(exc), basculer=False)
            resultat = self._statut_versement(demande.reference_externe, cree_le=timezone.now(), type_='refunds')
            return resultat or ResultatVersement(INCERTAIN, erreur=str(exc))
        etat = str(donnees.get('status') or '') if isinstance(donnees, dict) else ''
        if etat in ('ACCEPTED', 'ENQUEUED'):
            return ResultatVersement(EN_COURS, provider_reference=demande.reference_externe)
        if etat == 'DUPLICATE_IGNORED':
            return ResultatVersement(INCERTAIN, provider_reference=demande.reference_externe,
                                     erreur='PawaPay : remboursement déjà enregistré.')
        # La doc montre aussi « rejectionReason » pour les refus de remboursement
        raison = (donnees.get('failureReason') or donnees.get('rejectionReason') or {}) if isinstance(donnees, dict) else {}
        code = str(raison.get('failureCode') or raison.get('rejectionCode') or (f'HTTP {statut}' if statut >= 400 else ''))
        message = str(raison.get('failureMessage') or raison.get('rejectionMessage') or '')
        # Un remboursement ne bascule jamais vers un autre agrégateur : il vise CE dépôt.
        return ResultatVersement(ECHEC, erreur=f'PawaPay {code} {message}'.strip()[:300], basculer=False)

    def _statut_versement(self, payout_id, cree_le=None, type_='payouts'):
        try:
            trouve, data = _rechercher(type_, payout_id)
        except ErreurPawaPay:
            return None
        if trouve == 'NOT_FOUND':
            from datetime import timedelta
            if cree_le and cree_le < timezone.now() - timedelta(minutes=5):
                return ResultatVersement(ECHEC, erreur='Versement jamais arrivé chez PawaPay.')
            return None
        etat = str(data.get('status') or '')
        if etat == 'COMPLETED':
            return ResultatVersement(VERSE, provider_reference=payout_id)
        if etat == 'FAILED':
            code, message = _motif(data)
            return ResultatVersement(ECHEC, provider_reference=payout_id,
                                     erreur=f'PawaPay {code} {message}'.strip()[:300], basculer=code not in NUMERO_FAUX)
        return ResultatVersement(EN_COURS, provider_reference=payout_id)  # ACCEPTED, ENQUEUED, PROCESSING, IN_RECONCILIATION

    def verifier_versement(self, tentative, demande=None):
        identifiant = tentative.provider_reference or tentative.reference_externe
        if not identifiant or not self.est_configure():
            return None
        type_ = 'payouts'
        if tentative.objet == 'remboursement':
            from core.models import RemboursementClient
            pk = tentative.reference.removeprefix('REMB-')
            if pk.isdigit() and RemboursementClient.objects.filter(pk=pk, mode='api').exists():
                type_ = 'refunds'
        return self._statut_versement(identifiant, cree_le=tentative.created_at, type_=type_)
