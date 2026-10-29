from pathlib import Path
import os
import sys

BASE_DIR = Path(__file__).resolve().parent.parent

# Charge un fichier .env local s'il existe (dev). En prod (cPanel/Passenger), les
# variables sont fournies par l'environnement — python-dotenv est alors facultatif.
try:
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / '.env')
except Exception:
    pass


def _env_bool(name, default):
    """Lit un booléen depuis l'environnement, insensible à la casse.
    Accepte true/false, 1/0, yes/no, on/off (ex. DEBUG=False)."""
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in ('1', 'true', 'yes', 'on')


# DEBUG=True par défaut pour le dev local ; la prod DOIT poser DEBUG=False.
DEBUG = _env_bool('DEBUG', True)

# En production (DEBUG=False), SECRET_KEY DOIT venir de l'environnement.
SECRET_KEY = os.environ.get('SECRET_KEY')
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = 'django-insecure-dev-only-change-me'
    else:
        raise RuntimeError('SECRET_KEY manquante : définissez la variable d\'environnement SECRET_KEY en production.')

# En dev, on autorise tout ; en prod, liste explicite via ALLOWED_HOSTS.
_default_hosts = '*' if DEBUG else 'localhost,127.0.0.1'
ALLOWED_HOSTS = [h.strip() for h in os.environ.get('ALLOWED_HOSTS', _default_hosts).split(',') if h.strip()]

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'corsheaders',
    'rest_framework',
    'rest_framework_simplejwt',
    'drf_spectacular',
    'django_rq',
    'channels',
    'core',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    # Avant tout middleware qui modifie la réponse : compresse le JSON de l'API
    'core.middleware_compression.GZipApiMiddleware',
    'corsheaders.middleware.CorsMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'backend.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                # Clé CARTO disponible dans TOUS les gabarits (cartes Leaflet)
                'core.context_processors.cartes',
                'core.context_processors.alertes_admin',
            ],
        },
    },
]

WSGI_APPLICATION = 'backend.wsgi.application'


# Base de données MySQL (cPanel). Les identifiants viennent des variables
# d'environnement : AUCUN secret n'est écrit en dur dans le code (sinon il finit
# dans Git). Le mot de passe DOIT être fourni via DB_PASSWORD.
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.mysql',
        'NAME': os.environ.get('DB_NAME', 'ch6973134ef1cfd_menu'),
        'USER': os.environ.get('DB_USER', 'ch6973134ef1cfd_yan'),
        'PASSWORD': os.environ.get('DB_PASSWORD', ''),
        'HOST': os.environ.get('DB_HOST', 'localhost'),
        'PORT': os.environ.get('DB_PORT', '3306'),
        'CONN_MAX_AGE': 600,
    }
}

# Dev local sans MySQL : DB_ENGINE=sqlite dans backend/.env → db.sqlite3.
if os.environ.get('DB_ENGINE', '').lower() == 'sqlite':
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.sqlite3',
            'NAME': BASE_DIR / 'db.sqlite3',
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

AUTH_USER_MODEL = 'core.User'

LANGUAGE_CODE = 'fr-fr'
TIME_ZONE = 'Africa/Douala'
USE_I18N = True
USE_TZ = True

STATIC_URL = '/static/'
STATICFILES_DIRS = [BASE_DIR / 'static']
STATIC_ROOT = BASE_DIR / 'staticfiles'

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Stockage : les médias uploadés passent par un stockage qui translittère les
# noms accentués en ASCII (évite les UnicodeEncodeError sur locale ASCII/POSIX).
STORAGES = {
    'default': {
        'BACKEND': 'core.storage.ASCIIFileSystemStorage',
    },
    'staticfiles': {
        # Manifeste + compression WhiteNoise, mais tolérant : un fichier oublié
        # par collectstatic ne fait plus de 500 (cf. core/storage.py).
        'BACKEND': 'core.storage.ManifesteTolerantStorage',
    },
}

# En dev, le stockage « manifeste » est trop strict : tout {% static %} vers un
# fichier absent de staticfiles.json lève une ValueError (donc un 500) tant que
# collectstatic n'a pas été relancé. On le désactive pour le dev local ; la prod
# (DEBUG=False) garde le manifeste + la compression WhiteNoise.
if DEBUG:
    STORAGES['staticfiles']['BACKEND'] = 'django.contrib.staticfiles.storage.StaticFilesStorage'

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

LOGIN_URL = '/admin-panel/login/'
LOGIN_REDIRECT_URL = '/admin-panel/'

# CORS : tout autorisé en dev ; en prod, liste blanche via CORS_ALLOWED_ORIGINS.
if DEBUG:
    CORS_ALLOW_ALL_ORIGINS = True
else:
    CORS_ALLOW_ALL_ORIGINS = False
    CORS_ALLOWED_ORIGINS = [
        o.strip() for o in os.environ.get('CORS_ALLOWED_ORIGINS', '').split(',') if o.strip()
    ]

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': (
        'rest_framework_simplejwt.authentication.JWTAuthentication',
    ),
    # Défaut FERMÉ. Sans cette ligne, DRF retombe sur AllowAny : une vue qui
    # oublie ses permissions devient publique en silence. Avec ce défaut, le
    # même oubli renvoie 401 — l'erreur se voit au lieu d'exposer des données.
    # Les vues réellement publiques déclarent explicitement AllowAny.
    'DEFAULT_PERMISSION_CLASSES': (
        'rest_framework.permissions.IsAuthenticated',
    ),
    'DEFAULT_THROTTLE_CLASSES': (
        'rest_framework.throttling.AnonRateThrottle',
        'rest_framework.throttling.UserRateThrottle',
        'rest_framework.throttling.ScopedRateThrottle',
    ),
    'DEFAULT_THROTTLE_RATES': {
        'anon': '60/min',
        'user': '240/min',
        'auth': '10/min',   # login / register (anti brute-force)
        'partner_catalog': '120/min',   # partenaires API — lecture catalogue
        'partner_orders': '30/min',     # partenaires API — création de commande
        'partner_apply': '5/hour',      # candidature KYB (anonyme, anti-spam)
    },
    # Auto-introspection du schéma pour drf-spectacular (Swagger/Redoc de
    # l'API Partenaires uniquement — voir core/partner_urls.py). N'affecte
    # que la génération du schéma, jamais le traitement des requêtes.
    'DEFAULT_SCHEMA_CLASS': 'drf_spectacular.openapi.AutoSchema',
}

# ─── drf-spectacular (doc OpenAPI de l'API Partenaires) ─────────────────────
SPECTACULAR_SETTINGS = {
    'TITLE': 'Menu — API Partenaires',
    'DESCRIPTION': (
        "Catalogue restaurants et création de commandes pour les plateformes "
        "tierces intégrées à Menu. Authentification par clé API + "
        "signature HMAC-SHA256 (voir /partenaires/documentation/)."
    ),
    'VERSION': '1.0.0',
    # Un seul schéma, celui de core.partner_urls (voir SpectacularAPIView) :
    # ne doit JAMAIS introspecter /api/ (app mobile), surface interne non
    # destinée à des tiers.
    'SERVE_INCLUDE_SCHEMA': False,
}

# En-têtes de sécurité (actifs uniquement en production).
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SECURE_SSL_REDIRECT = _env_bool('SECURE_SSL_REDIRECT', True)
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True
    SECURE_HSTS_PRELOAD = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    X_FRAME_OPTIONS = 'DENY'
    CSRF_TRUSTED_ORIGINS = [
        o.strip() for o in os.environ.get('CSRF_TRUSTED_ORIGINS', '').split(',') if o.strip()
    ]

# ─── Connexion Google / Apple (app mobile) ──────────────────────────────────────
# Identifiants d'app acceptés comme audience des idTokens (core/social_auth.py).
# Google : ID client « Application Web » ET ID client iOS (Google Cloud >
# Identifiants), séparés par une virgule. Apple : bundle ID de l'app iOS.
# Ce ne sont pas des secrets, mais sans eux la connexion est refusée.
GOOGLE_CLIENT_IDS = [c.strip() for c in os.environ.get('GOOGLE_CLIENT_IDS', '').split(',') if c.strip()]
APPLE_CLIENT_IDS = [c.strip() for c in os.environ.get('APPLE_CLIENT_IDS', 'cm.cambus.menu').split(',') if c.strip()]

# ─── CamerPay ─────────────────────────────────────────────────────────────────
# Passerelle de paiement camerounaise (camerpay.biz) : Orange Money, MTN MoMo,
# cartes, PayPal. Les clés viennent UNIQUEMENT des variables d'environnement
# (jamais en dur dans le code : un secret ne doit pas se retrouver dans Git).
# Définissez-les en cPanel (prod) ou dans un fichier .env non versionné (dev).
CAMERPAY_TOKEN = os.environ.get('CAMERPAY_TOKEN', '')
CAMERPAY_BASE_URL = os.environ.get('CAMERPAY_BASE_URL', 'https://camerpay.biz/api')
# Secret webhook (dashboard CamerPay > API & webhooks) : sert à vérifier la
# signature HMAC-SHA256 de chaque notification de paiement. La vérification
# est TOUJOURS appliquée (pas de bascule dev/prod) : sans secret configuré,
# aucun webhook n'est accepté — voir core.api_views.camerpay_notify.
CAMERPAY_CALLBACK_SECRET = os.environ.get('CAMERPAY_CALLBACK_SECRET', '')
# URL de base publique de l'application (callback_url / return_url CamerPay)
APP_BASE_URL = os.environ.get('APP_BASE_URL', 'https://menu.cambus.cm')

# ─── CamerPay Décaissement (payout / cashout) ───────────────────────────────────
# Versement vers un bénéficiaire (retrait restaurant), via POST /payouts/batch.
# Tant que désactivé, les retraits sont traités manuellement (aucun versement auto).
CAMERPAY_PAYOUT_ENABLED = _env_bool('CAMERPAY_PAYOUT_ENABLED', False)
# Alerte admin quand le solde d'un agrégateur de retrait passe sous ce montant
# (0 = seulement quand les soldes ne couvrent plus les retraits en attente).
SEUIL_ALERTE_SOLDE_RETRAIT = int(os.environ.get('SEUIL_ALERTE_SOLDE_RETRAIT', '0') or 0)

# ─── Autres agrégateurs de paiement (activés depuis l'admin → Paiements) ──
# Les secrets restent ICI (variables d'environnement), jamais en base.
# CinetPay API v1 : clé (sk_test_… bac à sable / sk_live_… production) + mot
# de passe API du panel. Un compte = un pays : CINETPAY_API_KEY_CI… pour les autres.
CINETPAY_API_KEY = os.environ.get('CINETPAY_API_KEY', '')
CINETPAY_API_PASSWORD = os.environ.get('CINETPAY_API_PASSWORD', '')
CINETPAY_BASE_URL = os.environ.get('CINETPAY_BASE_URL', '')  # vide = déduite de la clé
CINETPAY_PAYS = os.environ.get('CINETPAY_PAYS', 'CM')  # pays du compte de CINETPAY_API_KEY
for _pays in ('CI', 'BF', 'ML', 'SN', 'TG', 'GN', 'CM', 'BJ', 'CD', 'NE'):
    globals()[f'CINETPAY_API_KEY_{_pays}'] = os.environ.get(f'CINETPAY_API_KEY_{_pays}', '')
    globals()[f'CINETPAY_API_PASSWORD_{_pays}'] = os.environ.get(f'CINETPAY_API_PASSWORD_{_pays}', '')
CAMPAY_USERNAME = os.environ.get('CAMPAY_USERNAME', '')
CAMPAY_PASSWORD = os.environ.get('CAMPAY_PASSWORD', '')
CAMPAY_WEBHOOK_KEY = os.environ.get('CAMPAY_WEBHOOK_KEY', '')
# Campay : démo https://demo.campay.net/api — production https://www.campay.net/api
CAMPAY_BASE_URL = os.environ.get('CAMPAY_BASE_URL', 'https://demo.campay.net/api')
# Jeton permanent (APP KEYS de l'app Campay) : remplace username/password si fourni
CAMPAY_PERMANENT_TOKEN = os.environ.get('CAMPAY_PERMANENT_TOKEN', '')
PAWAPAY_API_TOKEN = os.environ.get('PAWAPAY_API_TOKEN', '')
# PawaPay v2 : bac à sable https://api.sandbox.pawapay.io — production https://api.pawapay.io
PAWAPAY_BASE_URL = os.environ.get('PAWAPAY_BASE_URL', 'https://api.sandbox.pawapay.io')

# ─── Partenaires API (KYB + authentification par clé signée HMAC) ──────────────
# Les identifiants API partenaires (core.models_partenaire.APICredential et
# PartenaireWebhookConfig) stockent un secret HMAC CHIFFRÉ, jamais hashé : un
# HMAC exige de pouvoir re-signer avec le secret, ce qu'un hash à sens unique
# (comme pour un mot de passe) rend impossible. Générez la clé avec :
#   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
PARTNER_SECRET_ENCRYPTION_KEY = os.environ.get('PARTNER_SECRET_ENCRYPTION_KEY', '')
if not PARTNER_SECRET_ENCRYPTION_KEY:
    if DEBUG:
        # Dev uniquement : clé dérivée de SECRET_KEY pour fonctionner sans
        # configuration. La prod DOIT fournir la sienne (voir la levée ci-dessous),
        # exactement comme SECRET_KEY et CAMERPAY_CALLBACK_SECRET plus haut.
        import base64
        import hashlib
        PARTNER_SECRET_ENCRYPTION_KEY = base64.urlsafe_b64encode(
            hashlib.sha256(SECRET_KEY.encode()).digest()
        ).decode()
    else:
        raise RuntimeError(
            'PARTNER_SECRET_ENCRYPTION_KEY manquante : définissez-la en production '
            '(chiffrement des secrets API partenaires).'
        )

# Tolérance sur l'horodatage d'une requête partenaire signée (anti-rejeu) : au-delà,
# une requête — même valablement signée — est refusée. Voir core/partner_auth.py.
PARTNER_REQUEST_TIMESTAMP_TOLERANCE = 300  # secondes

# Délai max d'attente d'un webhook sortant vers un partenaire (ne doit jamais
# bloquer longtemps la requête qui change le statut d'une commande).
PARTNER_WEBHOOK_TIMEOUT = 3  # secondes

# ─── CARTO (fonds de carte) ─────────────────────────────────────────────────────
# Depuis 2025, CARTO exige une clé API sur ses tuiles basemaps.cartocdn.com
# (sinon un filigrane "API KEY REQUIRED" s'affiche sur la carte). Clé gratuite
# jusqu'à 5M requêtes/mois : https://carto.com/basemaps/apikey/
# Nom accepté sous les deux formes : CARTO_API_KEY ou PUBLIC_CARTO_API_KEY
# (celle qu'utilise le .env, partagée avec l'app Expo).
CARTO_API_KEY = (os.environ.get('CARTO_API_KEY') or os.environ.get('PUBLIC_CARTO_API_KEY') or '').strip()

# ─── E-mail (boîte menu@cambus.cm, cPanel) ──────────────────────────────────
# SMTP uniquement (envoi) : rien dans ce backend ne relève le courrier entrant
# (IMAP/POP3), donc ces deux-là ne sont pas configurés ici — juste documentés
# dans .env.example pour un client mail externe.
# Tant qu'EMAIL_HOST_PASSWORD est vide, Django bascule sur la console (dev) :
# aucun envoi ne peut échouer silencieusement faute de configuration.
EMAIL_HOST = os.environ.get('EMAIL_HOST', 'mail.cambus.cm')
EMAIL_PORT = int(os.environ.get('EMAIL_PORT', '465'))
EMAIL_HOST_USER = os.environ.get('EMAIL_HOST_USER', 'menu@cambus.cm')
EMAIL_HOST_PASSWORD = os.environ.get('EMAIL_HOST_PASSWORD', '')
EMAIL_USE_SSL = _env_bool('EMAIL_USE_SSL', True)   # port 465 = SSL direct
EMAIL_USE_TLS = _env_bool('EMAIL_USE_TLS', False)  # port 587 = STARTTLS (l'un OU l'autre, jamais les deux)
DEFAULT_FROM_EMAIL = os.environ.get('DEFAULT_FROM_EMAIL', EMAIL_HOST_USER)
# Envoi SMTP des e-mails clients en arrière-plan (bienvenue, code OTP…) :
# une boîte mail lente ne doit pas faire attendre la requête. Désactivé en test.
EMAIL_ASYNC = _env_bool('EMAIL_ASYNC', 'test' not in sys.argv)
EMAIL_BACKEND = (
    # SMTP avec vérification SSL via certifi (cf. core/mail_backend.py)
    'core.mail_backend.EmailBackend' if EMAIL_HOST_PASSWORD
    else 'django.core.mail.backends.console.EmailBackend'
)

# Destinataires des alertes internes (livraison bloquée depuis plus d'une
# heure). Liste vide par défaut : aucun envoi tant que la variable d'env n'a
# pas été renseignée (voir .env.example). Plusieurs adresses séparées par une
# virgule.
ADMIN_ALERT_EMAILS = [
    e.strip() for e in os.environ.get('ADMIN_ALERT_EMAILS', '').split(',') if e.strip()
]

from datetime import timedelta
SIMPLE_JWT = {
    'ACCESS_TOKEN_LIFETIME': timedelta(days=7),
    'REFRESH_TOKEN_LIFETIME': timedelta(days=30),
    'AUTH_HEADER_TYPES': ('Bearer',),
}

# ─── Redis : cache + couche WebSocket ────────────────────────
#
# Piloté par la variable d'environnement REDIS_URL.
#   • ABSENTE (dev)  → cache local par-process + WebSockets en mémoire. Simple,
#     zéro dépendance, MAIS ne fonctionne qu'avec UN seul worker.
#   • PRÉSENTE (prod) → Redis partagé. C'est ce qui rend le multi-worker viable :
#     sans lui, une notification envoyée par un worker n'atteint pas un client
#     connecté à un autre worker (cf. montée en charge).
#
# Redis rend ainsi trois services d'une seule brique : cache, channel layer, et
# (plus tard) broker de tâches asynchrones.
REDIS_URL = os.environ.get('REDIS_URL', '').strip()

if REDIS_URL:
    CACHES = {
        'default': {
            'BACKEND': 'django_redis.cache.RedisCache',
            'LOCATION': REDIS_URL,
            'OPTIONS': {
                'CLIENT_CLASS': 'django_redis.client.DefaultClient',
                # Un Redis indisponible ne doit pas faire tomber le site :
                # on sert alors sans cache plutôt que de renvoyer une erreur.
                'IGNORE_EXCEPTIONS': True,
            },
        }
    }
else:
    CACHES = {
        'default': {
            'BACKEND': 'django.core.cache.backends.locmem.LocMemCache',
        }
    }

# ─── Temps réel : WebSocket (optionnel) ──────────────────────────────────────
# REALTIME_WS=1 seulement si le backend tourne sous un serveur ASGI (Daphne /
# Uvicorn, cf. backend/asgi.py). Sur hébergement mutualisé (Passenger/WSGI),
# laisser à 0 : l'app reste sur /api/sync (polling léger, versions en base).
REALTIME_WS = os.environ.get('REALTIME_WS', '0').strip().lower() in ('1', 'true', 'oui')
CHANNEL_LAYERS = (
    {'default': {'BACKEND': 'channels_redis.core.RedisChannelLayer', 'CONFIG': {'hosts': [REDIS_URL]}}}
    if REDIS_URL else
    {'default': {'BACKEND': 'channels.layers.InMemoryChannelLayer'}}  # un seul process
)

# ─── File de tâches asynchrones (django-rq) ─────────────────────────────────
# Le « plus tard » annoncé au-dessus, pour ne pas bloquer une requête (ex.
# livreur qui confirme une livraison) le temps d'un appel HTTP sortant (ex.
# webhook partenaire, cf. core/tasks.py). Comme le cache/channel layer,
# REDIS_URL absente → pas de RQ configuré et core/tasks.py retombe sur un
# appel synchrone (dev sans Redis local).
if REDIS_URL:
    RQ_QUEUES = {
        'default': {'URL': REDIS_URL, 'DEFAULT_TIMEOUT': 30},
    }


# ─── Paiement en espèces depuis l'app mobile ─────────────────────────────────
# Désactivé : l'app ne propose que MTN/Orange Money. Une commande en espèces
# est confirmée sans encaissement préalable — ne l'activer qu'avec un vrai
# processus de collecte du cash (voir checkout_groupe.mode_paiement_app).
PAIEMENT_ESPECES_APP = _env_bool('PAIEMENT_ESPECES_APP', False)
