"""Contrat commun des adaptateurs d'agrégateurs de paiement."""
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Optional

# Statuts internes, communs à tous les agrégateurs (cf. Transaction.STATUT_CHOICES)
COMPLETE = 'complete'
ECHOUEE = 'echouee'
REMBOURSEE = 'remboursee'
EN_ATTENTE = None  # rien à faire : on attend la suite

FLUX_REDIRECTION = 'redirection'  # page de paiement hébergée (WebView)
FLUX_PUSH = 'push'                # demande envoyée sur le téléphone (USSD / appli)


@dataclass
class DemandePaiement:
    """Tout ce qu'un adaptateur peut utiliser pour lancer un paiement."""
    reference: str             # notre référence unique (EEUEZ-…, EEUEZG-…, RESA-…)
    montant: int               # montant entier dans la devise
    devise: str                # XAF, XOF…
    pays_code: str             # CM, CI, SN…
    operateur: str             # mtn_momo, orange_money, wave… (peut être vide)
    telephone: str = ''        # numéro du payeur (format libre, normalisé par l'adaptateur)
    email: str = ''
    nom_client: str = ''
    description: str = ''
    url_notification: str = ''  # webhook de CET agrégateur
    url_retour: str = ''        # page de fin de paiement surveillée par l'app


@dataclass
class ResultatLancement:
    ok: bool
    provider_reference: str = ''
    payment_url: str = ''
    flux: str = FLUX_REDIRECTION
    message: str = ''            # pour le client (flux push : « Validez sur votre téléphone… »)
    erreur: str = ''             # message d'erreur lisible
    # True si l'échec vient de l'agrégateur lui-même (réseau, 5xx, service
    # indisponible) : on peut alors basculer sur un autre. False si la
    # demande est invalide (numéro, montant…) : basculer ne servirait à rien.
    panne_agregateur: bool = False
    # Secret propre à la transaction pour authentifier son webhook (CinetPay
    # notify_token) : conservé dans le journal, jamais renvoyé au client.
    jeton_notification: str = ''
    reference_externe: str = ''  # identifiant envoyé à l'agrégateur pour cette tentative
    brut: dict = field(default_factory=dict)


@dataclass
class EvenementPaiement:
    """Résultat normalisé d'un webhook ou d'une vérification de statut."""
    reference: str
    provider_reference: str
    statut: Optional[str]        # COMPLETE / ECHOUEE / REMBOURSEE / None (en cours)
    montant: Optional[str] = None
    devise: Optional[str] = None  # devise payée, si l'agrégateur la donne
    brut: dict = field(default_factory=dict)


# ─── Versements (retraits restaurants, paiements livreurs) ───
VERSE = 'paye'          # argent reçu par le bénéficiaire
EN_COURS = 'en_cours'   # accepté par l'agrégateur, résultat à venir
ECHEC = 'echec'         # CERTAIN : aucun argent n'est parti
INCERTAIN = 'incertain'  # on ne sait pas (délai dépassé, 5xx) : ne JAMAIS renvoyer ailleurs


@dataclass
class DemandeVersement:
    reference: str              # PAYOUT-12 / PAYLIV-34 (notre objet)
    reference_externe: str      # unique par tentative, envoyé à l'agrégateur (idempotence)
    montant: int
    devise: str
    pays_code: str
    operateur: str
    telephone: str
    beneficiaire: str = ''
    motif: str = ''
    url_notification: str = ''
    # Remboursement d'un dépôt chez le même agrégateur (PawaPay /v2/refunds) :
    # identifiant du dépôt d'origine ; vide = versement ordinaire.
    depot_reference: str = ''


@dataclass
class ResultatVersement:
    statut: str                  # VERSE / EN_COURS / ECHEC / INCERTAIN
    provider_reference: str = ''
    erreur: str = ''
    # Sur ECHEC uniquement : un autre agrégateur pourrait-il réussir ?
    # (solde insuffisant, panne, refus de service) — False si le numéro est faux.
    basculer: bool = True
    jeton_notification: str = ''
    brut: dict = field(default_factory=dict)


def demande_peut_etre_partie(exc):
    """False seulement si l'on est SÛR que la requête n'a jamais atteint
    l'agrégateur (connexion impossible). Un délai de lecture dépassé ou une
    connexion coupée en cours de route : la demande a peut-être été traitée."""
    import requests
    if isinstance(exc, requests.ConnectTimeout):
        return False
    if isinstance(exc, requests.ConnectionError) and not isinstance(exc, requests.ReadTimeout):
        texte = str(exc)
        return not any(signe in texte for signe in (
            'NewConnectionError', 'NameResolutionError', 'Failed to resolve', 'Connection refused',
            'nodename nor servname', 'Name or service not known'))
    return True


class NotificationVersement(Exception):
    """Levée par lire_webhook quand la notification concerne un VERSEMENT :
    le webhook commun relit alors son statut chez l'agrégateur."""

    def __init__(self, tentative):
        super().__init__(tentative.reference)
        self.tentative = tentative


class WebhookInvalide(Exception):
    """Signature absente/incorrecte ou corps illisible : réponse 400/403."""

    def __init__(self, message, code_http=403):
        super().__init__(message)
        self.code_http = code_http


class Adaptateur:
    code = ''
    nom = ''
    flux = FLUX_REDIRECTION
    # Opérateurs pris en charge par pays : {'CM': {'mtn_momo', 'orange_money'}, …}
    couverture: dict = {}
    # Variables .env requises pour fonctionner
    variables_env: tuple = ()
    implemente = True

    def est_configure(self):
        from django.conf import settings
        return all(getattr(settings, v, '') for v in self.variables_env)

    def est_configure_pour(self, pays_code):
        """Identifiants présents pour ce pays (certains agrégateurs en ont un par pays)."""
        return self.est_configure()

    def etat_cles(self):
        """[(variable, présente)] pour l'admin — jamais les valeurs."""
        from django.conf import settings
        return [(v, bool(getattr(settings, v, ''))) for v in self.variables_env]

    def tester_connexion(self):
        """[(libellé, ok, message)] — vérifie l'accès réel à l'API (bouton admin)."""
        ok = self.est_configure()
        return [('', ok, 'Clés présentes (pas de test réseau pour cet agrégateur).' if ok else 'Clés manquantes dans le .env.')]

    def environnement(self):
        """« Bac à sable » / « Production » si l'agrégateur le distingue."""
        return ''

    def soldes(self):
        """[{'pays', 'montant', 'devise'}] disponibles pour les versements ;
        [] si l'agrégateur ne l'expose pas. Lève une exception si injoignable."""
        return []

    # ─── Versements ───
    retraits = False  # l'agrégateur sait-il verser vers un compte Mobile Money ?

    def nouvelle_reference_externe(self, reference):
        """Identifiant unique d'une tentative de versement (lettres, chiffres, tirets, ≤ 30)."""
        import secrets
        return f'{reference}-{secrets.token_hex(3).upper()}'[-30:]

    def retraits_possibles(self, pays_code):
        return self.retraits and self.est_configure_pour(pays_code)

    def verser(self, demande: 'DemandeVersement') -> 'ResultatVersement':
        raise NotImplementedError

    # False : l'agrégateur n'expose pas le statut d'un versement — l'admin le
    # confirme à la main.
    versements_verifiables = True
    # Au-delà, un versement sans résultat déclenche l'alerte « bloqué »
    # (CamerPay : approbation manuelle de chaque lot, donc plus long).
    delai_versement_normal = timedelta(minutes=45)

    def verifier_versement(self, tentative, demande=None) -> 'Optional[ResultatVersement]':
        """Statut réel d'un versement (VERSE / ECHEC / EN_COURS), None si inconnu.
        `demande` : la demande d'origine, pour un renvoi idempotent si la réponse s'est perdue."""
        return None

    def couvre(self, pays_code, operateur):
        ops = self.couverture.get(pays_code)
        return ops is not None and (not operateur or operateur in ops)

    def lancer(self, demande: DemandePaiement) -> ResultatLancement:
        raise NotImplementedError

    def lire_webhook(self, request) -> EvenementPaiement:
        raise NotImplementedError

    def verifier(self, provider_reference: str, reference: str = '') -> Optional[EvenementPaiement]:
        """Statut réel chez l'agrégateur (None si injoignable)."""
        raise NotImplementedError

    def reponse_webhook(self):
        """Réponse HTTP attendue par l'agrégateur une fois le webhook traité."""
        from django.http import HttpResponse
        return HttpResponse('OK')
