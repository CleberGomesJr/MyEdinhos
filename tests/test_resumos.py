"""Resumos dos dashboards (E3): resultado do mês, fluxo, categorias, saldos, contas do mês,
maior categoria e cartões."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.db.models import Categoria, Conta, TipoCategoria
from app.domain import cartoes, contas, lancamentos, resumos
from app.domain.competencia import Competencia
from app.domain.datas import hoje as hoje_real

OUTUBRO = Competencia(2026, 10)
HOJE = date(2026, 10, 29)


@pytest.fixture
def conta(sessao) -> Conta:
    conta = sessao.scalar(select(Conta))
    contas.salvar(
        sessao,
        {"nome": conta.nome, "tipo": "corrente", "saldo_inicial": "5.000,00",
         "data_saldo_inicial": "2026-09-01"},
        conta,
    )  # fmt: skip
    return conta


@pytest.fixture
def cartao(sessao, conta):
    return cartoes.salvar(
        sessao,
        {"nome": "Cartão Teste", "limite": "1.000,00", "dia_fechamento": "19",
         "dia_vencimento": "26", "compra_no_fechamento": "fatura_atual",
         "conta_pagamento_id": str(conta.id)},
    )  # fmt: skip


def _nova_conta(sessao, nome: str, tipo: str, saldo: str) -> Conta:
    dados = {"nome": nome, "tipo": tipo, "saldo_inicial": saldo, "data_saldo_inicial": "2026-09-01"}
    return contas.salvar(sessao, dados)


def _categoria(sessao, nome: str) -> int:
    return sessao.scalar(select(Categoria.id).where(Categoria.nome == nome))


def _lancar(sessao, conta, tipo, valor, dia, categoria="Mercado", **extra):
    dados = {"tipo": tipo, "conta_id": str(conta.id), "valor": valor, "descricao": categoria,
             "data": dia, "pago": "1", **{k: str(v) for k, v in extra.items()}}  # fmt: skip
    if tipo != "transferencia":
        dados["categoria_id"] = str(_categoria(sessao, categoria))
    return lancamentos.salvar(sessao, dados)


def _compra_cartao(sessao, cartao, valor, dia, categoria="Mercado"):
    return lancamentos.salvar(
        sessao,
        {"tipo": "saida", "meio": "cartao", "cartao_id": str(cartao.id), "valor": valor,
         "descricao": "Compra", "data": dia, "categoria_id": str(_categoria(sessao, categoria))},
    )  # fmt: skip


# ───────── E3-01 ─────────


def test_resultado_por_competencia_inclui_cartao_e_ignora_transferencias(sessao, conta, cartao):
    poupanca = _nova_conta(sessao, "Poupança", "poupanca", "0")
    _lancar(sessao, conta, "entrada", "1.000,00", "2026-10-05", "Salário")
    _lancar(sessao, conta, "saida", "300,00", "2026-10-06")
    _compra_cartao(sessao, cartao, "200,00", "2026-10-07")
    _lancar(sessao, conta, "transferencia", "100,00", "2026-10-08", conta_destino_id=poupanca.id)
    fatura = cartoes.obter_fatura(sessao, cartao, OUTUBRO)
    cartoes.pagar(
        sessao, fatura, {"valor": "200,00", "data": "2026-10-26", "conta_id": str(conta.id)}
    )

    resultado = resumos.resultado(sessao, OUTUBRO)
    assert (resultado.entradas, resultado.saidas, resultado.saldo) == (100000, 50000, 50000)
    assert resultado.taxa_poupanca == Decimal(50)
    assert resumos.resultado(sessao, Competencia(2026, 9)).taxa_poupanca is None


def test_fluxo_dos_ultimos_12_meses(sessao, conta):
    _lancar(sessao, conta, "saida", "50,00", "2026-09-10")
    _lancar(sessao, conta, "entrada", "80,00", "2026-10-10", "Salário")
    fluxo = resumos.fluxo(sessao, OUTUBRO)
    assert len(fluxo) == 12 and fluxo[0][0] == Competencia(2025, 11) and fluxo[-1][0] == OUTUBRO
    assert fluxo[-2][1].saidas == 5000 and fluxo[-1][1].entradas == 8000


def test_variacao():
    assert resumos.variacao(150, 100) == Decimal(50)
    assert resumos.variacao(-50, -100) == Decimal(50)  # saldo negativo que melhorou
    assert resumos.variacao(100, 0) is None


def test_saldo_total_diario_e_mensal(sessao, conta):
    _lancar(sessao, conta, "saida", "1.000,00", "2026-10-10")
    arquivada = _nova_conta(sessao, "Antiga", "corrente", "999,00")
    contas.definir_ativa(sessao, arquivada, False)

    assert resumos.saldo_total(sessao, HOJE) == 400000
    diario = resumos.saldo_diario(sessao, OUTUBRO, HOJE)
    assert len(diario) == 29 and diario[8][1] == 500000 and diario[9][1] == 400000
    assert resumos.saldo_diario(sessao, Competencia(2026, 11), HOJE) == []

    mensal = resumos.saldo_mensal(sessao, Competencia(2026, 12), HOJE)
    assert mensal[-1] == (OUTUBRO, 400000)  # novembro e dezembro ainda não aconteceram
    assert dict(mensal)[Competencia(2026, 9)] == 500000
    assert mensal[0][0] == Competencia(2026, 9)  # antes do primeiro saldo inicial: fora


def test_saldo_previsto_desconta_pendentes_e_faturas(sessao, conta, cartao):
    lancamentos.salvar(
        sessao,
        {"tipo": "saida", "conta_id": str(conta.id), "valor": "100,00", "descricao": "Luz",
         "data": "2026-11-10", "categoria_id": str(_categoria(sessao, "Moradia"))},
    )  # fmt: skip
    _compra_cartao(sessao, cartao, "300,00", "2026-10-25")  # vence 26/11
    assert resumos.saldo_previsto(sessao, Competencia(2026, 11), HOJE) == 500000 - 10000 - 30000


# ───────── E3-04 ─────────


def test_despesas_por_categoria_somam_na_mae_e_agrupam_outros(sessao, conta):
    moradia = sessao.get(Categoria, _categoria(sessao, "Moradia"))
    aluguel = Categoria(nome="Aluguel", tipo=TipoCategoria.SAIDA, pai=moradia, cor_slot=1)
    extras = [Categoria(nome=f"Extra {n}", tipo=TipoCategoria.SAIDA, cor_slot=n) for n in (1, 2)]
    sessao.add_all([aluguel, *extras])
    sessao.flush()
    valores = {"Moradia": "100,00", "Aluguel": "900,00", "Mercado": "800,00",
               "Assinaturas": "700,00", "Transporte": "600,00", "Saúde": "500,00",
               "Educação": "400,00", "Lazer": "300,00", "Restaurantes": "200,00",
               "Extra 1": "50,00", "Extra 2": "50,00"}  # fmt: skip
    for nome, valor in valores.items():
        _lancar(sessao, conta, "saida", valor, "2026-10-10", nome)

    fatias = resumos.despesas_por_categoria(sessao, OUTUBRO)
    assert [f.nome for f in fatias][:2] == ["Moradia", "Mercado"]
    assert fatias[0].valor == 100000  # Moradia + Aluguel
    assert len(fatias) == 8 and fatias[-1].nome == "Outros" and fatias[-1].slot == 0
    assert fatias[-1].valor == 30000  # Restaurantes + Extra 1 + Extra 2
    assert sum(f.percentual for f in fatias) == Decimal(100)


def test_despesas_sem_saidas(sessao):
    assert resumos.despesas_por_categoria(sessao, OUTUBRO) == []


# ───────── E3-06 / E3-13 / E3-15 ─────────


def test_saldos_por_conta_proporcionais(sessao, conta):
    _nova_conta(sessao, "Carteira", "dinheiro", "-1.250,00")
    itens = resumos.saldos_por_conta(sessao, HOJE)
    assert [(i.conta.nome, i.saldo, i.proporcao) for i in itens] == [
        (conta.nome, 500000, Decimal(100)),
        ("Carteira", -125000, Decimal(25)),
    ]


def _pendente(sessao, conta, descricao, dia, valor="10,00", categoria="Moradia", **extra):
    dados = {"tipo": "saida", "conta_id": str(conta.id), "valor": valor, "descricao": descricao,
             "data": dia, "categoria_id": str(_categoria(sessao, categoria)),
             **{k: str(v) for k, v in extra.items()}}  # fmt: skip
    return lancamentos.salvar(sessao, dados)


def test_contas_do_mes_com_pagas_pendentes_parcelas_e_faturas(sessao, conta, cartao):
    _pendente(sessao, conta, "Atrasada de setembro", "2026-09-20")
    _pendente(sessao, conta, "Aluguel", "2026-10-10", "1.000,00")
    (luz,) = _pendente(sessao, conta, "Luz", "2026-10-12", "150,00")
    lancamentos.marcar_pago(sessao, luz)  # conta paga continua na lista, marcada
    _lancar(sessao, conta, "saida", "80,00", "2026-10-13", "Mercado")  # gasto do dia: fica de fora
    _pendente(sessao, conta, "Notebook", "2026-10-15", "600,00", "Educação",
              repeticao="parcelado", parcelas=2)  # fmt: skip
    _pendente(sessao, conta, "Em 3 dias", "2026-11-01")  # vence no mês seguinte
    _compra_cartao(sessao, cartao, "70,00", "2026-10-01")  # fatura de outubro, vencida em 26/10
    _compra_cartao(sessao, cartao, "100,00", "2026-10-25")  # fatura de novembro

    contas_mes = resumos.contas_do_mes(sessao, OUTUBRO, HOJE)
    assert [(i.descricao, i.tipo, i.pago, i.atrasado) for i in contas_mes.itens] == [
        ("Atrasada de setembro", None, False, True),
        ("Aluguel", None, False, True),
        ("Luz", None, True, False),
        ("Notebook", "parcela", False, True),
        ("Fatura Cartão Teste", "fatura", False, True),
    ]
    assert contas_mes.itens[-1].fatura_id and contas_mes.itens[-1].detalhe == "Cartão"
    assert (contas_mes.total, contas_mes.pago, contas_mes.restante) == (153000, 15000, 138000)
    assert contas_mes.pagas == 1 and contas_mes.proxima.descricao == "Atrasada de setembro"
    assert [(d.dia.day, d.quantidade, d.pagas) for d in contas_mes.dias] == [
        (20, 1, 0), (10, 1, 0), (12, 1, 1), (15, 1, 0), (26, 1, 0),
    ]  # fmt: skip

    # Fora do mês atual não entram as atrasadas de outros meses.
    novembro = resumos.contas_do_mes(sessao, OUTUBRO.proxima(), HOJE)
    assert [(i.descricao, i.fatura_aberta) for i in novembro.itens] == [
        ("Em 3 dias", False),
        ("Notebook", False),
        ("Fatura Cartão Teste", True),
    ]


def test_fatura_paga_em_parte_mostra_o_que_falta(sessao, conta, cartao):
    _compra_cartao(sessao, cartao, "300,00", "2026-10-01")
    (resumo,) = [r for r in cartoes.resumir(sessao, cartoes.faturas_do_cartao(sessao, cartao), HOJE)
                 if r.total]  # fmt: skip
    pagamento = {"conta_id": str(conta.id), "valor": "100,00", "data": "2026-10-20"}
    cartoes.pagar(sessao, resumo.fatura, pagamento)
    (fatura,) = resumos.contas_do_mes(sessao, OUTUBRO, HOJE).itens
    assert (fatura.valor, fatura.valor_pago, fatura.restante, fatura.pago) == (
        30000, 10000, 20000, False,
    )  # fmt: skip


def test_maior_categoria_do_mes(sessao, conta):
    _lancar(sessao, conta, "saida", "50,00", "2026-10-03", "Mercado")
    for valor, dia in (("900,00", "2026-10-05"), ("120,00", "2026-10-06"), ("30,00", "2026-10-07")):
        _lancar(sessao, conta, "saida", valor, dia, "Moradia")
    maior = resumos.maior_categoria(sessao, OUTUBRO, quantidade=2)
    assert maior.categoria.nome == "Moradia" and maior.valor == 105000
    assert maior.quantidade == 3 and [i.valor_centavos for i in maior.maiores] == [90000, 12000]
    assert resumos.maior_categoria(sessao, OUTUBRO.proxima()) is None


def test_uso_do_limite_dos_cartoes(sessao, cartao):
    _compra_cartao(sessao, cartao, "750,00", "2026-10-25")
    (uso,) = resumos.uso_dos_cartoes(sessao, HOJE)
    assert (uso.usado, uso.percentual, uso.estado) == (75000, Decimal(75), "atencao")
    assert uso.fatura.total == 75000 and uso.fatura.fatura.referencia == "2026-11"


# ───────── Tela ─────────


def test_visao_geral_com_dados(cliente, sessao, conta):
    dia = hoje_real()
    _lancar(sessao, conta, "entrada", "2.000,00", dia.isoformat(), "Salário")
    _lancar(sessao, conta, "saida", "500,00", dia.isoformat(), "Mercado")
    sessao.commit()
    texto = cliente.get(f"/?mes={Competencia.de_data(dia)}").text
    assert "Saldo previsto" in texto and "75% da renda livre" in texto
    assert "Nas contas hoje" in texto
    assert 'id="grafico-fluxo"' in texto and 'id="grafico-saldo-mensal"' in texto
    assert "Gastos por categoria" in texto and "Total gasto" in texto and "R$ 500,00" in texto
    assert "Onde você mais gastou" in texto  # a maior categoria do mês (Mercado)
    assert "Contas a pagar" in texto and "Últimos lançamentos" in texto

    futuro = Competencia.de_data(dia + timedelta(days=62))
    assert "previsto, com pendentes e faturas" in cliente.get(f"/?mes={futuro}").text


def test_visao_geral_vazia(cliente):
    texto = cliente.get("/").text
    assert "Sem lançamentos nesses meses" in texto
    assert "Nada lançado em" in texto and "Nenhuma conta em" in texto
    assert "Sem gastos ainda" in texto


def test_conta_paga_pelo_botao_ou_editando_continua_nas_contas_do_mes(sessao, conta):
    (pelo_botao,) = _pendente(sessao, conta, "Água", "2026-10-08")
    lancamentos.marcar_pago(sessao, pelo_botao)
    (editada,) = _pendente(sessao, conta, "Gás", "2026-10-09")
    lancamentos.salvar(
        sessao,
        {"tipo": "saida", "conta_id": str(conta.id), "valor": "10,00", "descricao": "Gás",
         "data": "2026-10-09", "pago": "1", "categoria_id": str(_categoria(sessao, "Moradia"))},
        editada,
    )  # fmt: skip
    itens = resumos.contas_do_mes(sessao, OUTUBRO, HOJE).itens
    assert [(i.descricao, i.pago, i.vencimento.day) for i in itens] == [
        ("Água", True, 8),
        ("Gás", True, 9),
    ]
