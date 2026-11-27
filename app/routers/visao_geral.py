"""Visão geral (E3): saldo previsto do mês, gastos por categoria, maior categoria, contas do
mês, fluxo, saldos e cartões."""

from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.db.session import obter_sessao
from app.domain import assistente, contas, orcamentos, resumos
from app.domain.datas import hoje
from app.domain.recorrencias import gerar_pendentes, limite_geracao
from app.web import mes_da_requisicao, templates

router = APIRouter()
Sessao = Annotated[Session, Depends(obter_sessao)]


def _serie(nome: str, cor: str, valores: list[int]) -> dict:
    return {"nome": nome, "cor": cor, "valores": valores}


def _pct(parte: int, todo: int) -> Decimal | None:
    return Decimal(parte * 100) / Decimal(todo) if todo > 0 else None


def _saldo_do_mes(atual: resumos.Resultado, fatias: list[resumos.FatiaCategoria]) -> dict:
    """Barra do "Saldo previsto": a renda inteira; cada categoria ocupa sua parte e o trilho
    que sobra (sem cor) é o que fica livre. Gastando mais que a renda, a barra vai até o total
    gasto e um traço marca onde a renda acaba."""
    escala = max(atual.entradas, atual.saidas)
    return {
        "segmentos": [
            {
                "fatia": fatia,
                "largura": _pct(fatia.valor, escala),
                "pct_renda": _pct(fatia.valor, atual.entradas),
            }
            for fatia in fatias
        ],  # fmt: skip
        "pct_gastos": _pct(atual.saidas, atual.entradas),
        "marca_renda": _pct(atual.entradas, escala) if atual.saidas > atual.entradas else None,
    }


def _rosca(fatias: list[resumos.FatiaCategoria]) -> list[dict]:
    """Segmentos do gráfico de rosca em SVG (círculo com `pathLength` 100), com 2 px de respiro
    entre eles quando há mais de um."""
    respiro = Decimal("0.8") if len(fatias) > 1 else Decimal(0)
    inicio, segmentos = Decimal(0), []
    for fatia in fatias:
        comprimento = max(fatia.percentual - respiro, Decimal("0.2"))
        segmentos.append({"fatia": fatia, "comprimento": comprimento, "inicio": inicio})
        inicio += fatia.percentual
    return segmentos


@router.get("/")
def visao_geral(request: Request, sessao: Sessao):
    mes = mes_da_requisicao(request)
    dia = hoje()
    gerar_pendentes(sessao, limite_geracao(mes, dia))
    sessao.commit()

    # Sempre por competência: compras no cartão contam no mês em que foram feitas. A visão por
    # caixa continua existindo nos Relatórios, para quem quiser comparar.
    caixa = False
    anterior = mes.anterior()
    atual = resumos.resultado(sessao, mes, caixa)
    passado = resumos.resultado(sessao, anterior, caixa)
    futuro = mes.primeiro_dia > dia
    referencia = resumos.dia_de_referencia(mes, dia)
    saldo_hoje = resumos.saldo_total(sessao, referencia)
    saldo = {
        "futuro": futuro,
        "atual": mes.primeiro_dia <= dia <= mes.ultimo_dia,
        "referencia": referencia,
        "valor": resumos.saldo_previsto(sessao, mes, dia) if futuro else saldo_hoje,
        "variacao": None
        if futuro
        else resumos.variacao(saldo_hoje, resumos.saldo_total(sessao, anterior.ultimo_dia)),
        "faturas": resumos.faturas_a_pagar(sessao, mes.ultimo_dia, dia),
    }

    fluxo = resumos.fluxo(sessao, mes, caixa=caixa)
    grafico_fluxo = {
        "rotulos": [m.rotulo_curto for m, _ in fluxo],
        "formato": "brl",
        "series": [
            _serie("Entradas", "entrada", [r.entradas for _, r in fluxo]),
            _serie("Saídas", "saida", [r.saidas for _, r in fluxo]),
        ],
    }
    diario = resumos.saldo_diario(sessao, mes, dia)
    categorias = resumos.despesas_por_categoria(sessao, mes, caixa)
    orcamento = orcamentos.listar(sessao, mes)
    maior = resumos.maior_categoria(sessao, mes)
    limite_maior = next(
        (ln for ln in orcamento if maior and ln.categoria.id == maior.categoria.id and ln.limite),
        None,
    )
    mensal = resumos.saldo_mensal(sessao, mes, dia)

    contexto = {
        "assistente_pendente": assistente.pendente(sessao),
        "anterior": anterior,
        "resultado": atual,
        "variacao_entradas": resumos.variacao(atual.entradas, passado.entradas),
        "variacao_saidas": resumos.variacao(atual.saidas, passado.saidas),
        "saldo": saldo,
        "saldo_mes": _saldo_do_mes(atual, categorias),
        "fluxo": grafico_fluxo,
        "tem_fluxo": any(r.entradas or r.saidas for _, r in fluxo),
        "categorias": categorias,
        "rosca": _rosca(categorias),
        "maior": maior,
        "maior_pct_renda": _pct(maior.valor, atual.entradas) if maior else None,
        "limite_maior": limite_maior,
        "orcamento": [ln for ln in orcamento if ln.limite][:5],
        "saldo_diario": {
            "rotulos": [d.strftime("%d/%m") for d, _ in diario],
            "formato": "brl",
            "series": [_serie("Saldo", "patrimonio", [v for _, v in diario])],
        },
        "saldo_mensal": {
            "rotulos": [m.rotulo_curto for m, _ in mensal],
            "formato": "brl",
            "series": [_serie("Saldo", "patrimonio", [v for _, v in mensal])],
        },
        "tem_saldo": bool(contas.listar(sessao)) and bool(mensal),
        "contas": resumos.saldos_por_conta(sessao, referencia),
        "ultimos": resumos.ultimos(sessao, dia),
        "contas_do_mes": resumos.contas_do_mes(sessao, mes, dia),
        "cartoes": resumos.uso_dos_cartoes(sessao, dia),
        "hoje": dia,
    }
    sessao.commit()  # a fatura aberta de cada cartão passa a existir
    return templates.TemplateResponse(request, "pages/visao_geral.html", contexto)
