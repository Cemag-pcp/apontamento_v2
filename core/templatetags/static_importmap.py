"""Import map dos módulos JS com hash no nome.

Em produção os arquivos estáticos ganham hash no nome (app.a1b2c3.js) e são
cacheados por 1 ano. O template carrega o módulo com hash, mas os `import`
dentro dos JS (`import ... from './outro.js'`) continuam apontando para o nome
sem hash. Resultado: o navegador baixa uma segunda cópia do módulo, sem hash,
que pode estar desatualizada no cache há meses. Com isso a mesma tela roda
código novo e antigo ao mesmo tempo.

O import map diz ao navegador "/static/js/outro.js -> /static/js/outro.<hash>.js".
Todo import cai na versão com hash: um módulo só, sempre o atual. Não
reescreve os arquivos, então os imports circulares entre os JS continuam
funcionando.
"""
import json
import posixpath
import re

from django import template
from django.conf import settings
from django.contrib.staticfiles.storage import staticfiles_storage
from django.utils.safestring import mark_safe

register = template.Library()

_IMPORT_RE = re.compile(
    r"""(?:import|export)(?s:[\s\{][^;]*?)\s*from\s*['"](?P<a>[^'"]+)['"]"""
    r"""|import\s*\(\s*['"](?P<b>[^'"]+)['"]\s*\)"""
    r"""|import\s*['"](?P<c>[^'"]+)['"]"""
)

_cache = None


def _alvo(origem, especificador):
    """Nome do estático importado (relativo ao STATIC_ROOT), ou None."""
    if '?' in especificador or '#' in especificador:
        return None
    static_url = settings.STATIC_URL
    if especificador.startswith(static_url):
        return especificador[len(static_url):]
    if especificador.startswith(('./', '../')):
        return posixpath.normpath(posixpath.join(posixpath.dirname(origem), especificador))
    return None


def _montar_mapa():
    hashed = getattr(staticfiles_storage, 'hashed_files', None)
    if not hashed:
        # Desenvolvimento (sem hash): o navegador já usa os nomes reais
        return {}

    mapa = {}
    for nome in list(hashed):
        if not nome.endswith(('.js', '.mjs')):
            continue
        try:
            with staticfiles_storage.open(nome) as arquivo:
                conteudo = arquivo.read().decode('utf-8', errors='ignore')
        except Exception:
            continue
        if 'import' not in conteudo and 'export' not in conteudo:
            continue
        for m in _IMPORT_RE.finditer(conteudo):
            alvo = _alvo(nome, m.group('a') or m.group('b') or m.group('c'))
            if alvo and alvo in hashed:
                mapa[settings.STATIC_URL + alvo] = staticfiles_storage.url(alvo)
    return mapa


@register.simple_tag
def importmap_static():
    global _cache
    if _cache is None:
        try:
            _cache = _montar_mapa()
        except Exception:
            _cache = {}
    if not _cache:
        return ''
    conteudo = json.dumps({'imports': _cache}, separators=(',', ':')).replace('<', '\\u003c')
    return mark_safe(f'<script type="importmap">{conteudo}</script>')
