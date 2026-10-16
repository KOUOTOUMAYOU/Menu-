"""Adaptateur Campay (Cameroun : MTN Mobile Money, Orange Money).

Référence : documentation publique officielle (collection Postman « CamPay API »,
documenter.getpostman.com/view/2391374/T1LV8PVA).

  POST /token/                      {username, password} → token (≈ 1 h)
  POST /collect/                    demande envoyée sur le téléphone (code PIN)
  POST /get_payment_link/           lien de paiement (si pas de numéro exploitable)
  GET  /transaction/{reference}/    PENDING / SUCCESSFUL / FAILED
  GET  /balance/                    soldes (test de connexion)
  Webhook (GET ou POST selon l'app Campay) : status, reference, amount…,
  signature = JWT HS256 signé avec la clé webhook de l'application.

Le webhook est authentifié par sa signature, puis le statut est TOUJOURS relu
via /transaction/ : la signature ne lie pas la notification à une transaction
précise, une signature interceptée ne doit rien pouvoir valider.
"""
import hashlib
import json
import logging
import re
import uuid

import jwt
import requests as http
from django.conf import settings
from django.core.cache import cache

from ..base import (
    COMPLETE, ECHOUEE, FLUX_PUSH, FLUX_REDIRECTION,
    ECHEC, EN_COURS, INCERTAIN, VERSE,
    Adaptateur, DemandePaiement, DemandeVersement, EvenementPaiement, NotificationVersement,
    ResultatLancement, ResultatVersement, WebhookInvalide, demande_peut_etre_partie,
)

logger = logging.getLogger(__name__)

URL_BAC_A_SABLE = 'https://demo.campay.net/api'
URL_PRODUCTION = 'https://www.campay.net/api'
DELAIS = (5, 25)

STATUTS = {'SUCCESSFUL': COMPLETE, 'FAILED': ECHOUEE}  # PENDING → en cours
# Erreurs de la demande (doc) : un autre agrégateur ne ferait pas mieux
ERREURS_DEMANDE = {
    'ER101': 'Numéro de téléphone invalide.',
    'ER102': 'Seuls les numéros MTN et Orange sont acceptés.',
    'ER201': 'Montant invalide.',
}
USSD = {'mtn_momo': '*126#', 'orange_money': '#150*50#'}


class ErreurCampay(Exception):
    def __init__(self, message, panne=True, envoye=True):
        super().__init__(message)
        # envoye : la requête a-t-elle pu atteindre Campay ? (décisif pour un versement)
        self.panne, self.envoye = panne, envoye


def url_api():
    return (getattr(settings, 'CAMPAY_BASE_URL', '') or URL_BAC_A_SABLE).rstrip('/')


def telephone_campay(numero):
    """« 6 90 11 22 33 » / « +237690112233 » → « 237690112233 » ; '' si ce
    n'est pas un mobile camerounais."""
    chiffres = re.sub(r'\D', '', numero or '')
    if chiffres.startswith('00'):
        chiffres = chiffres[2:]
    if len(chiffres) == 9:
        chiffres = '237' + chiffres
    return chiffres if re.fullmatch(r'2376\d{8}', chiffres) else ''


def _appel(methode, chemin, jeton='', corps=None):
    entetes = {'Accept': 'application/json', 'Content-Type': 'application/json'}
    if jeton:
        entetes['Authorization'] = f'Token {jeton}'
    try:
        resp = http.request(methode, f'{url_api()}{chemin}', json=corps, headers=entetes, timeout=DELAIS)
    except http.Timeout as exc:
        raise ErreurCampay('Campay ne répond pas (délai dépassé).', envoye=demande_peut_etre_partie(exc))
    except http.RequestException as exc:
        raise ErreurCampay(f'Campay injoignable ({type(exc).__name__}).', envoye=demande_peut_etre_partie(exc))
    if resp.status_code >= 500:
        raise ErreurCampay(f'Campay indisponible (HTTP {resp.status_code}).')
    try:
        donnees = resp.json()
    except ValueError:
        raise ErreurCampay(f'Réponse Campay illisible (HTTP {resp.status_code}).')
    return resp.status_code, donnees if isinstance(donnees, dict) else {'_liste': donnees}


def _jeton(forcer=False):
    permanent = getattr(settings, 'CAMPAY_PERMANENT_TOKEN', '')
    if permanent:
        return permanent
    utilisateur = getattr(settings, 'CAMPAY_USERNAME', '')
    mot_de_passe = getattr(settings, 'CAMPAY_PASSWORD', '')
    if not (utilisateur and mot_de_passe):
        raise ErreurCampay('Identifiants Campay absents (.env).')
    cle = f'campay:jeton:{hashlib.sha256((utilisateur + url_api()).encode()).hexdigest()[:16]}'
    if not forcer:
        jeton = cache.get(cle)
        if jeton:
            return jeton
    statut, donnees = _appel('POST', '/token/', corps={'username': utilisateur, 'password': mot_de_passe})
    jeton = donnees.get('token') or ''
    if not jeton:
        # Jamais les identifiants dans le message (journal, e-mails d'alerte)
        raise ErreurCampay(f'Connexion Campay refusée (HTTP {statut}) : vérifiez CAMPAY_USERNAME / CAMPAY_PASSWORD '
                           f'et que les clés correspondent à {"la démo" if "demo." in url_api() else "la production"}.')
    try:
        duree = int(donnees.get('expires_in') or 3600)
    except (TypeError, ValueError):
        duree = 3600
    cache.set(cle, jeton, max(60, duree - 120))
    return jeton


def _jeton_refuse(statut, donnees):
    """Campay répond aussi 401 pour des erreurs MÉTIER (ex. ER301 solde
    insuffisant, constaté en bac à sable) : seul un 401 sans code d'erreur
    signifie un jeton expiré."""
    return (statut == 401 and not donnees.get('error_code')
            and not getattr(settings, 'CAMPAY_PERMANENT_TOKEN', ''))


def _appel_authentifie(methode, chemin, corps=None):
    """Appel avec jeton ; une seule reconnexion si le jeton est refusé."""
    statut, donnees = _appel(methode, chemin, _jeton(), corps)
    if _jeton_refuse(statut, donnees):
        statut, donnees = _appel(methode, chemin, _jeton(forcer=True), corps)
    return statut, donnees


def _message_erreur(donnees):
    code = str(donnees.get('error_code') or donnees.get('code') or '')
    texte = donnees.get('message') or donnees.get('detail') or donnees.get('error') or ''
    if not texte:
        texte = '; '.join(f'{k} : {v}' for k, v in donnees.items() if k not in ('status',))[:200]
    libelle = ERREURS_DEMANDE.get(code, '')
    # Le message de Campay est souvent plus précis (ex. « Maximum amount is 25.00 XAF »)
    detail = f'{libelle} ({texte})' if libelle and texte else (libelle or texte)
    return code, f'Campay {code + " " if code else ""}{detail}'.strip()


class Campay(Adaptateur):
    code = 'campay'
    nom = 'Campay'
    flux = FLUX_PUSH
    couverture = {'CM': {'mtn_momo', 'orange_money'}}
    variables_env = ('CAMPAY_USERNAME', 'CAMPAY_PASSWORD', 'CAMPAY_WEBHOOK_KEY')

    # ─── Configuration ───
    def est_configure(self):
        acces = getattr(settings, 'CAMPAY_PERMANENT_TOKEN', '') or (
            getattr(settings, 'CAMPAY_USERNAME', '') and getattr(settings, 'CAMPAY_PASSWORD', ''))
        # Sans clé webhook, impossible d'authentifier les notifications : inutilisable
        return bool(acces and getattr(settings, 'CAMPAY_WEBHOOK_KEY', ''))

    def est_configure_pour(self, pays_code):
        return pays_code == 'CM' and self.est_configure()

    def etat_cles(self):
        permanent = bool(getattr(settings, 'CAMPAY_PERMANENT_TOKEN', ''))
        etat = [('CAMPAY_PERMANENT_TOKEN', True)] if permanent else [
            (v, bool(getattr(settings, v, ''))) for v in ('CAMPAY_USERNAME', 'CAMPAY_PASSWORD')]
        return etat + [('CAMPAY_WEBHOOK_KEY', bool(getattr(settings, 'CAMPAY_WEBHOOK_KEY', '')))]

    def environnement(self):
        if not self.est_configure():
            return ''
        return 'Bac à sable' if 'demo.' in url_api() else 'Production'

    def soldes(self):
        statut, solde = _appel_authentifie('GET', '/balance/')
        if statut >= 400 or solde.get('total_balance') is None:
            raise ErreurCampay(_message_erreur(solde)[1])
        return [{'pays': 'CM', 'montant': int(float(solde['total_balance'])), 'devise': solde.get('currency') or 'XAF'}]

    def tester_connexion(self):
        if not self.est_configure():
            return [('', False, 'Clés manquantes dans le .env (identifiants + clé webhook).')]
        try:
            _jeton(forcer=True)
            statut, solde = _appel_authentifie('GET', '/balance/')
        except ErreurCampay as exc:
            return [('CM', False, str(exc))]
        if statut >= 400:
            return [('CM', False, _message_erreur(solde)[1])]
        total = solde.get('total_balance')
        detail = f' · solde {total} {solde.get("currency") or "XAF"} (MTN {solde.get("mtn_balance")}, Orange {solde.get("orange_balance")})' if total is not None else ''
        return [('CM', True, f'Connexion OK{detail}.')]

    # ─── Lancement ───
    def lancer(self, demande: DemandePaiement) -> ResultatLancement:
        if demande.pays_code != 'CM' or demande.devise != 'XAF':
            return ResultatLancement(ok=False, erreur='Campay ne fonctionne qu’au Cameroun (XAF).', panne_agregateur=True)
        if demande.operateur and demande.operateur not in self.couverture['CM']:
            return ResultatLancement(ok=False, erreur='Campay ne propose que MTN et Orange.', panne_agregateur=True)
        if not self.est_configure():
            return ResultatLancement(ok=False, erreur='Identifiants Campay absents.', panne_agregateur=True)

        # external_reference est idempotent chez Campay (même valeur = même
        # transaction renvoyée) et doit être un UUID4 unique (doc) : un nouveau
        # par tentative, sinon une relance renverrait l'ancienne, échouée.
        externe = str(uuid.uuid4())
        telephone = telephone_campay(demande.telephone)
        description = (demande.description or demande.reference)[:100]
        try:
            if telephone:
                statut, donnees = _appel_authentifie('POST', '/collect/', {
                    'amount': str(int(demande.montant)), 'currency': 'XAF', 'from': telephone,
                    'description': description, 'external_reference': externe,
                })
            else:
                prenom, _, nom = (demande.nom_client or '').partition(' ')
                statut, donnees = _appel_authentifie('POST', '/get_payment_link/', {
                    'amount': str(int(demande.montant)), 'currency': 'XAF', 'description': description,
                    'external_reference': externe, 'first_name': prenom, 'last_name': nom, 'email': demande.email,
                    'redirect_url': demande.url_retour,
                    'failure_redirect_url': demande.url_retour.replace('/payment/success/', '/payment/failed/'),
                    'payment_options': 'MOMO',
                })
        except ErreurCampay as exc:
            return ResultatLancement(ok=False, erreur=str(exc), panne_agregateur=exc.panne)

        reference = str(donnees.get('reference') or '')
        if statut >= 400 or not reference:
            code, erreur = _message_erreur(donnees)
            logger.warning('Campay : lancement refusé pour %s — %s', demande.reference, erreur)
            # Erreurs documentées (numéro, opérateur, montant) : pas de bascule ;
            # identifiants refusés ou réponse inattendue : le secours peut encaisser.
            return ResultatLancement(ok=False, erreur=erreur[:300],
                                     panne_agregateur=code not in ERREURS_DEMANDE and statut not in (400,))

        if telephone:
            ussd = USSD.get(demande.operateur) or USSD.get(str(donnees.get('operator') or '').lower() + '_momo', '')
            message = 'Validez le paiement sur votre téléphone avec votre code secret Mobile Money.'
            if ussd:
                message += f' Pas de demande ? Composez {ussd}.'
            return ResultatLancement(ok=True, provider_reference=reference, flux=FLUX_PUSH, message=message,
                                     reference_externe=externe)
        lien = donnees.get('link') or ''
        if not lien.startswith('https://'):
            return ResultatLancement(ok=False, erreur='Lien de paiement Campay invalide.', panne_agregateur=True)
        return ResultatLancement(ok=True, provider_reference=reference, payment_url=lien, flux=FLUX_REDIRECTION,
                                 reference_externe=externe)

    # ─── Webhook ───
    def lire_webhook(self, request) -> EvenementPaiement:
        from core.models import TentativePaiement

        if request.method == 'POST' and 'application/json' in (request.content_type or ''):
            try:
                params = json.loads(request.body.decode('utf-8') or '{}')
            except (ValueError, UnicodeDecodeError):
                raise WebhookInvalide('JSON invalide', 400)
        else:
            params = request.POST if request.method == 'POST' else request.GET
        if not hasattr(params, 'get'):
            raise WebhookInvalide('Corps invalide', 400)

        signature = str(params.get('signature') or '')
        reference = str(params.get('reference') or '')
        if not signature or not reference:
            raise WebhookInvalide('signature ou reference manquante', 400)
        try:
            jwt.decode(signature, settings.CAMPAY_WEBHOOK_KEY, algorithms=['HS256'],
                       options={'require': [], 'verify_aud': False})
        except (jwt.InvalidTokenError, TypeError, ValueError):
            raise WebhookInvalide('Signature invalide', 403)

        if str(params.get('endpoint') or 'collect') == 'withdraw':
            versement = TentativePaiement.objects.filter(
                agregateur=self.code, sens='retrait', provider_reference=reference).first()
            if versement:
                raise NotificationVersement(versement)  # statut relu chez Campay
            raise WebhookInvalide('OK', 200)
        tentative = TentativePaiement.objects.filter(
            agregateur=self.code, sens='encaissement', provider_reference=reference).first()
        if not tentative:
            if str(params.get('status') or '').upper() == 'SUCCESSFUL':
                logger.error('Campay : paiement RÉUSSI pour une référence inconnue %s (externe %s, %s XAF).',
                             reference, params.get('external_reference'), params.get('amount'))
            raise WebhookInvalide('OK', 200)  # on n'insiste pas : rien à appliquer

        evenement = self.verifier(reference, tentative.reference)
        if evenement is None:
            raise WebhookInvalide('Statut Campay momentanément indisponible', 503)
        return evenement

    # ─── Vérification ───
    def verifier(self, provider_reference, reference=''):
        if not provider_reference or not self.est_configure():
            return None
        if not re.fullmatch(r'[0-9A-Za-z-]{8,64}', provider_reference):
            return None
        try:
            statut, donnees = _appel_authentifie('GET', f'/transaction/{provider_reference}/')
        except ErreurCampay as exc:
            logger.warning('Campay : statut indisponible pour %s — %s', provider_reference, exc)
            return None
        if statut >= 400 or str(donnees.get('reference') or provider_reference) != provider_reference:
            return None
        if str(donnees.get('endpoint') or 'collect') != 'collect':
            logger.error('Campay : %s n’est pas un encaissement (%s).', provider_reference, donnees.get('endpoint'))
            return None
        externe = str(donnees.get('external_reference') or '')
        from core.models import TentativePaiement
        attendu = (TentativePaiement.objects.filter(agregateur=self.code, provider_reference=provider_reference)
                   .values_list('reference_externe', flat=True).first()) or ''
        if attendu and externe and externe != attendu:
            logger.error('Campay : la transaction %s porte %s, pas %s.', provider_reference, externe, attendu)
            return None
        if not attendu and reference and externe and not externe.startswith(reference):
            logger.error('Campay : la transaction %s appartient à %s, pas à %s.', provider_reference, externe, reference)
            return None
        statut_campay = str(donnees.get('status') or '').upper()
        try:
            montant = str(int(float(donnees.get('amount')))) if donnees.get('amount') is not None else None
        except (TypeError, ValueError):
            montant = None
        return EvenementPaiement(
            reference=reference or re.sub(r'-[0-9A-F]{4}$', '', externe),
            provider_reference=provider_reference, statut=STATUTS.get(statut_campay), montant=montant,
            devise=str(donnees.get('currency') or '') or None,
            brut={'status': statut_campay, 'operator': donnees.get('operator'), 'code': donnees.get('code')},
        )

    # ─── Versements (/withdraw/) ───
    retraits = True

    def nouvelle_reference_externe(self, reference):
        return str(uuid.uuid4())  # external_reference Campay : UUID4 unique (doc)

    def verser(self, demande: DemandeVersement) -> ResultatVersement:
        telephone = telephone_campay(demande.telephone)
        if demande.pays_code != 'CM' or demande.devise != 'XAF':
            return ResultatVersement(ECHEC, erreur='Campay ne verse qu’au Cameroun (XAF).')
        if not telephone:
            return ResultatVersement(ECHEC, erreur='Numéro Mobile Money du bénéficiaire invalide.', basculer=False)
        try:
            jeton = _jeton()
        except ErreurCampay as exc:  # la demande de versement n'est pas partie
            return ResultatVersement(ECHEC, erreur=str(exc))
        return self._envoyer_retrait(demande, telephone, jeton)

    def _envoyer_retrait(self, demande, telephone, jeton):
        corps = {
            'amount': str(int(demande.montant)), 'to': telephone,
            'description': (demande.motif or demande.reference)[:100],
            # Idempotent : renvoyer la même valeur ne verse JAMAIS deux fois
            'external_reference': demande.reference_externe,
        }
        try:
            statut, donnees = _appel('POST', '/withdraw/', jeton, corps)
            if _jeton_refuse(statut, donnees):
                statut, donnees = _appel('POST', '/withdraw/', _jeton(forcer=True), corps)
        except ErreurCampay as exc:
            if exc.envoye:
                return ResultatVersement(INCERTAIN, erreur=str(exc))
            return ResultatVersement(ECHEC, erreur=str(exc))
        return self._lire_retrait(statut, donnees)

    @staticmethod
    def _lire_retrait(statut, donnees):
        reference = str(donnees.get('reference') or '')
        etat = str(donnees.get('status') or '').upper()
        if statut < 400 and reference:
            if etat == 'SUCCESSFUL':
                return ResultatVersement(VERSE, provider_reference=reference)
            if etat == 'FAILED':
                return ResultatVersement(ECHEC, provider_reference=reference,
                                         erreur=f'Campay : versement refusé ({donnees.get("reason") or "opérateur"}).')
            return ResultatVersement(EN_COURS, provider_reference=reference)
        code, erreur = _message_erreur(donnees)
        if code == 'ER301':
            erreur = 'Campay : solde insuffisant pour ce versement.'
        # Refus explicite = rien n'est parti ; un numéro faux échouerait partout.
        return ResultatVersement(ECHEC, erreur=erreur[:300], basculer=code not in ('ER101', 'ER102', 'ER201'))

    def verifier_versement(self, tentative, demande=None):
        if tentative.provider_reference:
            try:
                statut, donnees = _appel_authentifie('GET', f'/transaction/{tentative.provider_reference}/')
            except ErreurCampay:
                return None
            if statut >= 400 or str(donnees.get('endpoint') or 'withdraw') != 'withdraw':
                return None
            externe = str(donnees.get('external_reference') or '')
            if tentative.reference_externe and externe and externe != tentative.reference_externe:
                logger.error('Campay : le versement %s ne correspond pas à %s.', tentative.provider_reference, tentative.reference)
                return None
            return self._lire_retrait(200, donnees)
        if demande is None or not tentative.reference_externe:
            return None
        # Réponse perdue : Campay est idempotent sur external_reference, renvoyer
        # la MÊME demande renvoie le résultat de la première sans reverser.
        telephone = telephone_campay(demande.telephone)
        try:
            jeton = _jeton()
        except ErreurCampay:
            return None
        resultat = self._envoyer_retrait(demande, telephone, jeton)
        return None if resultat.statut == INCERTAIN else resultat
