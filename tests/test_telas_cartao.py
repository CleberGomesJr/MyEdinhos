"""Telas do cartão: cadastro, compra pelo drawer, fatura do mês, pagamento e estorno."""

import json

from sqlalchemy import select

from app.db.models import Cartao, Categoria, Conta, Fatura, Lancamento
from app.domain.competencia import Competencia
from app.domain.datas import hoje, somar_meses

HTMX = {"HX-Request": "true"}


def _eventos(resposta) -> dict:
    return json.loads(resposta.headers.get("HX-Trigger", "{}"))


def _cadastrar(cliente, sessao) -> Cartao:
    conta = sessao.scalar(select(Conta))
    resposta = cliente.post(
        "/cartoes",
        data={"nome": "Cartão Teste", "limite": "10.000,00", "dia_fechamento": "19",
              "dia_vencimento": "26", "compra_no_fechamento": "fatura_atual",
              "conta_pagamento_id": conta.id},
        headers=HTMX,
    )  # fmt: skip
    assert resposta.status_code == 204, resposta.text
    return sessao.scalar(select(Cartao))


def _comprar(cliente, sessao, cartao, **campos):
    mercado = sessao.scalar(select(Categoria.id).where(Categoria.nome == "Mercado"))
    dados = {"tipo": "saida", "meio": "cartao", "cartao_id": cartao.id, "valor": "120,00",
             "descricao": "Supermercado", "data": hoje().isoformat(), "categoria_id": mercado,
             "repeticao": "nao"}  # fmt: skip
    dados.update(campos)
    return cliente.post("/lancamentos", data=dados, headers=HTMX)


def test_tela_sem_cartao_tem_estado_vazio(cliente):
    texto = cliente.get("/cartoes").text
    assert "Nenhum cartão cadastrado" in texto


def test_drawer_so_mostra_pagar_com_quando_ha_cartao(cliente, sessao):
    assert "Pagar com" not in cliente.get("/lancamentos/novo", headers=HTMX).text
    _cadastrar(cliente, sessao)
    texto = cliente.get("/lancamentos/novo", headers=HTMX).text
    assert "Pagar com" in texto and "Cartão Teste" in texto


def test_cadastro_com_erros(cliente, sessao):
    resposta = cliente.post(
        "/cartoes", data={"nome": "", "limite": "", "dia_fechamento": "40"}, headers=HTMX
    )
    assert resposta.status_code == 422
    assert "Use um número de 1 a 31." in resposta.text


def test_compra_aparece_na_fatura_do_mes_e_pagamento(cliente, sessao):
    cartao = _cadastrar(cliente, sessao)
    assert _comprar(cliente, sessao, cartao).status_code == 204
    compra = sessao.scalar(select(Lancamento))
    referencia = Competencia.de_texto(compra.fatura.referencia)

    tela = cliente.get(f"/cartoes?mes={referencia}").text
    assert "Supermercado" in tela and "R$ 120,00" in tela
    assert "Pagar fatura · R$ 120,00" in tela  # o botão já diz quanto falta
    assert "Todos os cartões" not in tela  # com um só cartão, o resumo geral seria repetição
    lista = cliente.get(f"/lancamentos?mes={Competencia.de_data(compra.data)}").text
    assert "Cartão Teste" in lista and "−R$ 120,00" in lista

    formulario = cliente.get(f"/cartoes/faturas/{compra.fatura_id}/pagar", headers=HTMX).text
    assert 'value="120,00"' in formulario  # sugere o que falta pagar
    conta = sessao.scalar(select(Conta))
    pago = cliente.post(
        f"/cartoes/faturas/{compra.fatura_id}/pagamentos",
        data={"valor": "120,00", "data": hoje().isoformat(), "conta_id": conta.id},
        headers=HTMX,
    )
    assert pago.status_code == 204
    assert _eventos(pago)["toast"]["mensagem"] == (
        "Pagamento de R$ 120,00 registrado. Fatura quitada."
    )
    quitada = cliente.get(f"/cartoes?mes={referencia}").text
    assert "Nada a pagar" in quitada and "Pagar fatura ·" not in quitada

    pagamento = sessao.scalar(select(Lancamento).where(Lancamento.tipo == "transferencia"))
    lista = cliente.get(f"/lancamentos?mes={Competencia.de_data(hoje())}").text
    assert "Pagamento de fatura" in lista
    assert f"/cartoes/pagamentos/{pagamento.id}/editar" in lista

    estorno = cliente.delete(f"/lancamentos/{pagamento.id}", headers=HTMX)
    assert estorno.status_code == 204 and "desfazer" in _eventos(estorno)["toast"]


def test_pagamento_diz_se_quitou_ou_quanto_ainda_falta(cliente, sessao):
    cartao = _cadastrar(cliente, sessao)
    _comprar(cliente, sessao, cartao)  # R$ 120,00
    fatura_id = sessao.scalar(select(Lancamento)).fatura_id
    conta = sessao.scalar(select(Conta))

    def pagar(valor):
        resposta = cliente.post(
            f"/cartoes/faturas/{fatura_id}/pagamentos",
            data={"valor": valor, "data": hoje().isoformat(), "conta_id": conta.id},
            headers=HTMX,
        )
        return _eventos(resposta)["toast"]["mensagem"]

    assert pagar("50,00") == "Pagamento de R$ 50,00 registrado. Ainda faltam R$ 70,00."
    formulario = cliente.get(f"/cartoes/faturas/{fatura_id}/pagar", headers=HTMX).text
    assert "já pago R$ 50,00" in formulario and 'value="70,00"' in formulario
    assert pagar("70,00") == "Pagamento de R$ 70,00 registrado. Fatura quitada."


def test_com_varios_cartoes_a_tela_resume_o_gasto_de_cada_um(cliente, sessao):
    conta = sessao.scalar(select(Conta))
    for nome in ("Cartão Azul", "Cartão Roxo"):
        cliente.post(
            "/cartoes",
            data={"nome": nome, "limite": "5.000,00", "dia_fechamento": "19",
                  "dia_vencimento": "26", "compra_no_fechamento": "fatura_atual",
                  "conta_pagamento_id": conta.id},
            headers=HTMX,
        )  # fmt: skip
    azul, roxo = sessao.scalars(select(Cartao).order_by(Cartao.nome)).all()
    _comprar(cliente, sessao, azul, valor="100,00", descricao="Mercado do mês")
    _comprar(cliente, sessao, roxo, valor="250,00", descricao="Farmácia")
    mes = sessao.scalar(select(Fatura.referencia).where(Fatura.cartao_id == azul.id))

    texto = cliente.get(f"/cartoes?mes={mes}").text
    assert "Todos os cartões" in texto
    assert "R$ 350,00" in texto  # total das duas faturas
    assert f'href="#cartao-{azul.id}"' in texto and f'href="#cartao-{roxo.id}"' in texto
    assert "Pagar fatura · R$ 100,00" in texto and "Pagar fatura · R$ 250,00" in texto
    assert "Mercado do mês" in texto and "Farmácia" in texto


def test_fatura_vencida_de_outro_mes_aparece_como_aviso(cliente, sessao):
    cartao = _cadastrar(cliente, sessao)
    _comprar(cliente, sessao, cartao, data=somar_meses(hoje(), -3).isoformat())
    antiga = sessao.scalar(select(Lancamento)).fatura.referencia

    texto = cliente.get(f"/cartoes?mes={Competencia.atual()}").text
    assert "ainda tem R$ 120,00 a pagar" in texto and f'/cartoes?mes={antiga}"' in texto
    # No mês da própria fatura, o aviso não a repete.
    assert "ainda tem R$ 120,00 a pagar" not in cliente.get(f"/cartoes?mes={antiga}").text


def test_menu_chama_a_tela_de_faturas_e_a_busca_acha_por_cartao(cliente):
    texto = cliente.get("/").text
    assert 'href="/cartoes"' in texto and '<span class="nav-rotulo">Faturas</span>' in texto
    assert 'data-busca="Faturas cartões cartão fatura"' in texto
    assert '<h1 class="pagina-titulo">Faturas</h1>' in cliente.get("/cartoes").text


def test_compra_retroativa_pelo_drawer(cliente, sessao):
    cartao = _cadastrar(cliente, sessao)
    formulario = cliente.get("/lancamentos/novo", headers=HTMX).text
    assert "Compra retroativa" in formulario and "Parcelas já pagas" in formulario
    assert "Data da parcela atual" in formulario

    resposta = _comprar(
        cliente, sessao, cartao, valor="1.000,00", descricao="Teclado", repeticao="parcelado",
        parcelas="10", retroativo="1", parcelas_pagas="7",
    )  # fmt: skip
    assert resposta.status_code == 204, resposta.text
    assert "7 já pagas" in _eventos(resposta)["toast"]["mensagem"]

    parcelas = sessao.scalars(select(Lancamento).order_by(Lancamento.parcela_n)).all()
    assert [p.retroativo for p in parcelas] == [True] * 7 + [False] * 3
    assert parcelas[7].data == hoje()  # a parcela atual fica na data informada

    # A parcela paga do mês passado aparece como "Já paga"; a deste mês, não.
    mes_passado = Competencia.de_data(somar_meses(hoje(), -1))
    assert "Já paga" in cliente.get(f"/lancamentos?mes={mes_passado}").text
    assert "Já paga" not in cliente.get(f"/lancamentos?mes={Competencia.de_data(hoje())}").text
    # A fatura daquela parcela aparece quitada, sem nenhum pagamento lançado.
    tela = cliente.get(f"/cartoes?mes={parcelas[6].fatura.referencia}").text
    assert "já pago" in tela
    assert not sessao.scalars(select(Lancamento).where(Lancamento.tipo == "transferencia")).all()


def test_compra_retroativa_com_erro_mostra_a_mensagem(cliente, sessao):
    cartao = _cadastrar(cliente, sessao)
    resposta = _comprar(
        cliente, sessao, cartao, repeticao="parcelado", parcelas="3", retroativo="1",
        parcelas_pagas="3",
    )  # fmt: skip
    assert resposta.status_code == 422
    assert "Precisa ser menor que o número de parcelas." in resposta.text
    assert not sessao.scalars(select(Lancamento)).all()


def test_filtro_por_cartao(cliente, sessao):
    cartao = _cadastrar(cliente, sessao)
    _comprar(cliente, sessao, cartao, descricao="No cartão")
    texto = cliente.get(f"/lancamentos?origem=cartao-{cartao.id}").text
    assert "No cartão" in texto
    texto = cliente.get(f"/lancamentos?origem=conta-{sessao.scalar(select(Conta.id))}").text
    assert "No cartão" not in texto


def test_navegar_meses_nao_cria_faturas_vazias(cliente, sessao):
    _cadastrar(cliente, sessao)
    for mes in ("2027-03", "2027-04", "2027-05"):
        assert cliente.get(f"/cartoes?mes={mes}").status_code == 200
    referencias = sessao.scalars(select(Fatura.referencia)).all()
    assert not {"2027-03", "2027-04", "2027-05"} & set(referencias)


def test_arquivar_cartao(cliente, sessao):
    cartao = _cadastrar(cliente, sessao)
    cliente.post(f"/cartoes/{cartao.id}/arquivar", headers=HTMX)
    texto = cliente.get("/cartoes").text
    assert "Arquivados" in texto
    assert "Pagar com" not in cliente.get("/lancamentos/novo", headers=HTMX).text
