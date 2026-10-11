"""Code d'agrégateur → adaptateur (instances partagées, sans état)."""
from .adaptateurs.pawapay import PawaPay
from .adaptateurs.campay import Campay
from .adaptateurs.camerpay import CamerPay
from .adaptateurs.cinetpay import CinetPay

ADAPTATEURS = {a.code: a for a in (CamerPay(), CinetPay(), Campay(), PawaPay())}


def adaptateur(code):
    return ADAPTATEURS.get(code)
