from pathlib import Path
import json
import os
import environ
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env()
environ.Env.read_env(os.path.join(BASE_DIR, '.env'))

SECRET_KEY = env('SECRET_KEY')

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',

    'cadastro',
    'usuario',
    'core',
    'inspecao',
    'sucata',

    'cadastro_almox',
    'core_almox',
    'solicitacao_almox',

    'apontamento_serra',
    'apontamento_usinagem',
    'apontamento_corte',
    'apontamento_prod_especiais',
    'apontamento_estamparia',
    'apontamento_pintura',
    'apontamento_montagem',
    'apontamento_solda',
    'apontamento_exped',
    'cargas',
    'compras',
    'comercial',
    'storages',
    'reuniao',
    'assistente_ia',
    'inventario',
    'visao',

    'corsheaders',

    'rest_framework',
    'rest_framework.authtoken',
]

REST_FRAMEWORK = {
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.TokenAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
}

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    # 'whitenoise.middleware.WhiteNoiseMiddleware', # temporario em dev

    # Antes do SessionMiddleware: ao reexecutar get_response() no retry,
    # a sessao e recarregada do zero junto com o resto da cadeia.
    'core.middleware.DBConnectionRetryMiddleware',

    'corsheaders.middleware.CorsMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    'django.middleware.common.BrokenLinkEmailsMiddleware',

    # middleware personalizado para perfis de usuário
    'core.middleware.RotaAccessMiddleware', 
    
]

ROOT_URLCONF = 'apontamento_v2.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [os.path.join(BASE_DIR, 'templates')],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
            ],
        },
    },
]

WSGI_APPLICATION = 'apontamento_v2.wsgi.application'
# ASGI/Daphne desabilitado (ver core/routing.py e apontamento_v2/asgi.py).

AUTH_PASSWORD_VALIDATORS = [
    {
        'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator',
    },
    {
        'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator',
    },
]

LANGUAGE_CODE = 'pt-br'
TIME_ZONE = 'America/Sao_Paulo'
USE_I18N = True
USE_TZ = True

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# E-mail / SMTP
EMAIL_BACKEND = 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = env('EMAIL_HOST', default='smtp.gmail.com')
EMAIL_PORT = env.int('EMAIL_PORT', default=587)
EMAIL_USE_TLS = env.bool('EMAIL_USE_TLS', default=True)
EMAIL_HOST_USER = env('EMAIL_HOST_USER', default='')
EMAIL_HOST_PASSWORD = env('EMAIL_HOST_PASSWORD', default='')
DEFAULT_FROM_EMAIL = env('EMAIL_DEFAULT_FROM', default=EMAIL_HOST_USER)

# Static files
STATIC_URL = 'static/'
STATICFILES_DIRS = [
    os.path.join(BASE_DIR, 'static/'),
    
    os.path.join(BASE_DIR, 'apontamento_serra/static'),
    os.path.join(BASE_DIR, 'apontamento_usinagem/static'),
    os.path.join(BASE_DIR, 'apontamento_corte/static'),
    os.path.join(BASE_DIR, 'apontamento_prod_especiais/static'),
    os.path.join(BASE_DIR, 'apontamento_estamparia/static'),
    os.path.join(BASE_DIR, 'apontamento_montagem/static'),
    os.path.join(BASE_DIR, 'apontamento_solda/static'),
    os.path.join(BASE_DIR, 'apontamento_pintura/static'),
    os.path.join(BASE_DIR, 'apontamento_exped/static'),

    os.path.join(BASE_DIR, 'cargas/static'),
    os.path.join(BASE_DIR, 'sucata/static'),
    os.path.join(BASE_DIR, 'inspecao/static'),
    os.path.join(BASE_DIR, 'cadastro/static'),
    os.path.join(BASE_DIR, 'compras/static'),
    os.path.join(BASE_DIR, 'comercial/static'),
]
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')

AWS_ACCESS_KEY_ID = env('AWS_ACCESS_KEY_ID')
AWS_SECRET_ACCESS_KEY = env('AWS_SECRET_ACCESS_KEY')
AWS_STORAGE_BUCKET_NAME = env('AWS_STORAGE_BUCKET_NAME')
AWS_S3_REGION_NAME = env('AWS_S3_REGION_NAME')

DEFAULT_FILE_STORAGE = 'storages.backends.s3boto3.S3Boto3Storage'

AWS_S3_CUSTOM_DOMAIN = f'{AWS_STORAGE_BUCKET_NAME}.s3.amazonaws.com'

MEDIA_URL = f'https://{AWS_S3_CUSTOM_DOMAIN}/'

# Define o diretório onde os arquivos de mídia serão armazenados
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')

RPA_API_KEY = env('RPA_API_KEY')

LOGIN_URL = '/core/login/'
LOGIN_REDIRECT_URL = '/core/'  
LOGOUT_REDIRECT_URL = '/core/login/'  

# Google Sheets - Compras
GSHEETS_SERVICE_ACCOUNT_INFO = {
    'type': env('type', default=''),
    'project_id': env('project_id', default=''),
    'private_key': env('private_key', default=''),
    'private_key_id': env('private_key_id', default=''),
    'client_email': env('client_email', default=''),
    'client_id': env('client_id', default=''),
    'auth_uri': env('auth_uri', default=''),
    'token_uri': env('token_uri', default=''),
    'auth_provider_x509_cert_url': env('auth_provider_x509_cert_url', default=''),
    'client_x509_cert_url': env('client_x509_cert_url', default=''),
    'universe_domain': env('universe_domain', default=''),
}

if not GSHEETS_SERVICE_ACCOUNT_INFO['private_key']:
    GSHEETS_SERVICE_ACCOUNT_INFO = json.loads(
        env('GSHEETS_SERVICE_ACCOUNT_JSON', default='{}')
    )

if GSHEETS_SERVICE_ACCOUNT_INFO.get('private_key') and "\\n" in GSHEETS_SERVICE_ACCOUNT_INFO['private_key']:
    GSHEETS_SERVICE_ACCOUNT_INFO['private_key'] = GSHEETS_SERVICE_ACCOUNT_INFO['private_key'].replace("\\n", "\n")

GSHEETS_COMPRAS_SPREADSHEET_NAME = env('GSHEETS_COMPRAS_SPREADSHEET_NAME', default='Análise Previsão de Consumo (CMM / NTP ) DEE')

GSHEETS_ESTOQUE_SPREADSHEET_ID = env('GSHEETS_ESTOQUE_SPREADSHEET_ID', default='1u2Iza-ocp6ROUBXG9GpfHvEJwLHuW7F2uiO583qqLIE')

GSHEETS_MAT_INDIRETO_SPREADSHEET_ID = env('GSHEETS_MAT_INDIRETO_SPREADSHEET_ID', default='1s6w-B4kqHiSOk6l9m8jA67-43b6l_ejWN-E2SWavoOs')

PLOOMES_USER_KEY = env('PLOOMES_USER_KEY', default='')

# Login da API/sistema do ERP (Innovaro). Fica só no .env / variáveis do
# Render: nunca no código (o repositório já foi público).
ERP_USER = env('ERP_USER', default='')
ERP_PASSWORD = env('ERP_PASSWORD', default='')

# Visão computacional: broker MQTT da CEMAG (só alcançável pela VPN Tailscale).
# Usado pelo comando `python manage.py escutar_visao`, que roda num processo separado.
VISAO_MQTT_HOST = env('VISAO_MQTT_HOST', default='')
VISAO_MQTT_PORT = env.int('VISAO_MQTT_PORT', default=1883)
VISAO_MQTT_USER = env('VISAO_MQTT_USER', default='')
VISAO_MQTT_PASS = env('VISAO_MQTT_PASS', default='')
# Vídeos da visão em bucket privado: o link s3:// é assinado na hora de assistir.
# Se o bucket for da Labworks, use as chaves de leitura deles aqui.
VISAO_VIDEO_AWS_ACCESS_KEY_ID = env('VISAO_VIDEO_AWS_ACCESS_KEY_ID', default=AWS_ACCESS_KEY_ID)
VISAO_VIDEO_AWS_SECRET_ACCESS_KEY = env('VISAO_VIDEO_AWS_SECRET_ACCESS_KEY', default=AWS_SECRET_ACCESS_KEY)
VISAO_VIDEO_AWS_REGION = env('VISAO_VIDEO_AWS_REGION', default=AWS_S3_REGION_NAME)
VISAO_VIDEO_LINK_EXPIRA = env.int('VISAO_VIDEO_LINK_EXPIRA', default=600)  # segundos
# Modo demonstração: enquanto não há vídeo real, toda peça sem vídeo mostra um
# clipe de exemplo (marcado como demonstração na tela). Nunca ligar em produção.
VISAO_VIDEO_DEMO = env.bool('VISAO_VIDEO_DEMO', default=False)
VISAO_VIDEO_DEMO_URLS = env.list('VISAO_VIDEO_DEMO_URLS', default=[
    'https://interactive-examples.mdn.mozilla.net/media/cc0-videos/flower.mp4',
    'https://interactive-examples.mdn.mozilla.net/media/cc0-videos/friday.mp4',
])
# Diferença aceitável (em peças) entre a câmera e o apontamento antes de marcar divergência
VISAO_TOLERANCIA_DIVERGENCIA = env.int('VISAO_TOLERANCIA_DIVERGENCIA', default=0)
# Peças contadas sem OP: só as das últimas N horas entram no aviso e podem ir para a próxima OP
VISAO_SEM_OP_JANELA_HORAS = env.int('VISAO_SEM_OP_JANELA_HORAS', default=12)
VISAO_MQTT_TOPICOS = env.list('VISAO_MQTT_TOPICOS', default=['vc/cemag/+/data', 'vc/cemag/+/status', 'vc/cemag/+/video'])

# CHANNEL_LAYERS removido junto com o Channels/Daphne (ver core/routing.py).
