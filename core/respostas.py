"""Respostas JSON padronizadas das APIs das telas (docs/padrao-telas.md, seção 1).

    return resposta_ok("Produto salvo.", item={...})
    return resposta_erro("Corrija os campos destacados.", erros={"codigo": "Já existe."})
    return resposta_erro("Sem permissão.", status=403)

O front (static/js/ui-padrao.js -> UI.enviar) entende esse formato: em erro,
`mensagem` vira o toast e `erros` destaca cada campo pelo `name`.
"""
from django.http import JsonResponse


def resposta_ok(mensagem="", status=200, **dados):
    return JsonResponse({"ok": True, "mensagem": mensagem, **dados}, status=status)


def resposta_erro(mensagem="Não foi possível concluir.", status=400, erros=None, **dados):
    return JsonResponse(
        {"ok": False, "mensagem": mensagem, "erros": erros or {}, **dados},
        status=status,
    )


def requisicao_fetch(request):
    """True quando a chamada veio do UI.enviar / UI.carregarParcial (sem recarregar a página)."""
    return request.headers.get("X-Requested-With") == "fetch"
