"""Dados de demonstração (E7-01): 12 meses fictícios para ver o app sem expor dados reais.

Cenário: pessoa que mora sozinha, estuda à noite, gasta pouco e investe a maior parte do que
sobra, com perfil conservador (cerca de R$ 60 mil investidos, a maior parte em renda fixa).

Tudo vai para `<pasta de dados>/demo/`, nunca para o banco real. Os códigos de ativos são
inventados e as cotações, simuladas: o app em modo demonstração não busca dados de mercado.
Sequência fixa de números aleatórios: gerar de novo dá os mesmos dados.
"""

import random
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.migracoes import aplicar_migracoes
from app.db.models import (
    Categoria,
    Conta,
    Cotacao,
    IndiceMacro,
    ProventoAnunciado,
    TipoProvento,
    TituloTesouro,
)
from app.db.session import criar_engine, criar_fabrica_sessao
from app.domain import (
    alocacao,
    assistente,
    ativos,
    cartoes,
    categorias,
    contas,
    lancamentos,
    mercado,
    objetivos,
    operacoes,
    orcamentos,
    proventos,
    regras,
)
from app.domain.competencia import Competencia
from app.domain.datas import hoje
from app.domain.dinheiro import formatar_brl
from app.domain.resumos import meses_ate

SEMENTE = 2026
ARQUIVOS_DO_BANCO = ("financas.db", "financas.db-wal", "financas.db-shm")

# Renda variável: código, nome, classe, setor, quantidade inicial, preço inicial, provento por
# unidade, tipo do provento, compra a cada aporte (quantidade; 0 = não compra mais).
CARTEIRA = (
    ("LOGI11", "FII Logística Exemplo", "fii", "Logística", 10, "98.00", "0.78", "rendimento", 2),
    ("PAPR11", "FII Papel Exemplo", "fii", "Papel (CRI)", 120, "9.60", "0.09", "rendimento", 25),
    ("ENER3", "Energia Exemplo", "acao", "Energia", 30, "31.00", "0.55", "dividendo", 8),
    ("SANE3", "Saneamento Exemplo", "acao", "Saneamento", 20, "48.00", "0.70", "dividendo", 0),
    ("BANC4", "Banco Exemplo", "acao", "Bancos", 40, "24.00", "0.32", "jcp", 10),
    ("MUND11", "ETF Mundo Exemplo", "etf", "Exterior", 10, "62.00", None, None, 4),
)  # fmt: skip

# Renda fixa: código, nome, classe, indexador, taxa, vencimento, reserva, valor inicial (R$).
RENDA_FIXA = (
    ("SELIC29", "Tesouro Selic 2029", "tesouro", "selic", None, "2029-03-01", True, "8.000,00"),
    ("CDB110", "CDB Exemplo 110% CDI", "renda_fixa", "cdi", "110", "2028-06-15", False, "5.000,00"),
    ("LCI94", "LCI Exemplo 94% CDI", "renda_fixa", "cdi", "94", "2027-12-10", False, "3.000,00"),
    ("IPCA35", "Tesouro IPCA+ 2035", "tesouro", "ipca", "6,8", "2035-05-15", False, "2.000,00"),
    ("PRE29", "Tesouro Prefixado 2029", "tesouro", "prefixado", "13,2", "2029-01-01", False, None),
)  # fmt: skip
# Aporte mensal em renda fixa, em rodízio (o prefixado entra a partir do 5º mês).
APORTES_RF = (("CDB110", "2.300,00"), ("SELIC29", "2.000,00"), ("IPCA35", "2.200,00"),
              ("LCI94", "2.300,00"), ("PRE29", "1.800,00"))  # fmt: skip

SUBCATEGORIAS = {
    "Moradia": ("Aluguel", "Condomínio", "Água", "Luz", "Internet", "Gás"),
    "Mercado": ("Compras da semana", "Feira e padaria"),
    "Assinaturas": ("Streaming", "Música", "Celular"),
    "Transporte": ("Ônibus e metrô", "Aplicativo"),
    "Saúde": ("Academia", "Farmácia", "Consultas"),
    "Educação": ("Faculdade", "Cursos e livros"),
    "Lazer": ("Cinema e shows", "Viagens"),
}


def _valor(centavos: int) -> str:
    return formatar_brl(centavos).replace("R$ ", "")


def _no_mes(mes: Competencia, dia: int) -> date:
    return date(mes.ano, mes.mes, min(dia, mes.ultimo_dia.day))


def _categorias(sessao: Session) -> dict[str, int]:
    principais = {c.nome: c for c in sessao.scalars(select(Categoria))}
    for pai, filhas in SUBCATEGORIAS.items():
        for nome in filhas:
            categorias.salvar(
                sessao,
                {"nome": nome, "tipo": "saida", "pai_id": str(principais[pai].id),
                 "icone": principais[pai].icone},
            )  # fmt: skip
    return {c.nome: c.id for c in sessao.scalars(select(Categoria))}


def _financas(sessao: Session, sorteio: random.Random, meses: list[Competencia], dia: date) -> int:
    """Lança 12 meses de vida financeira e devolve o id da conta corrente."""
    inicio = meses[0].primeiro_dia
    existente = sessao.scalar(select(Conta))  # banco novo vem sem conta: a demonstração cria a sua
    conta = contas.salvar(
        sessao,
        {"nome": "Conta corrente", "tipo": "corrente", "saldo_inicial": "2.400,00",
         "data_saldo_inicial": inicio.isoformat()},
        existente,
    )  # fmt: skip
    poupanca = contas.salvar(
        sessao,
        {"nome": "Poupança da viagem", "tipo": "poupanca", "saldo_inicial": "800,00",
         "data_saldo_inicial": inicio.isoformat()},
    )  # fmt: skip
    contas.salvar(
        sessao,
        {"nome": "Carteira (dinheiro)", "tipo": "dinheiro", "saldo_inicial": "150,00",
         "data_saldo_inicial": inicio.isoformat()},
    )  # fmt: skip
    cartao = cartoes.salvar(
        sessao,
        {"nome": "Cartão Exemplo", "limite": "4.500,00", "dia_fechamento": "19",
         "dia_vencimento": "26", "compra_no_fechamento": "fatura_atual",
         "conta_pagamento_id": str(conta.id)},
    )  # fmt: skip
    categoria = _categorias(sessao)
    atual = meses[-1]

    def lancar(tipo, centavos, data, nome, descricao, no_cartao=False, repetir=False, **extra):
        """`repetir`: no mês atual vira recorrência mensal (aparece em Recorrências e nos
        próximos meses); nos anteriores é um lançamento comum, já pago."""
        recorrente = repetir and Competencia.de_data(data) == atual
        if data > dia and not recorrente:
            return
        dados = {
            "tipo": tipo,
            "valor": _valor(centavos),
            "descricao": descricao,
            "data": data.isoformat(),
            "categoria_id": str(categoria[nome]),
            **extra,
        }
        if recorrente:
            dados["repeticao"] = "mensal"
        if no_cartao:
            dados |= {"meio": "cartao", "cartao_id": str(cartao.id)}
        else:
            dados["conta_id"] = str(conta.id)
            if data <= dia:
                dados["pago"] = "1"
        lancamentos.salvar(sessao, dados)

    for indice, mes in enumerate(meses):
        # Entradas
        lancar("entrada", 680000, _no_mes(mes, 5), "Salário", "Salário", repetir=True)
        if mes.mes == 11:
            lancar("entrada", 340000, _no_mes(mes, 28), "Salário", "13º salário (1ª parcela)")
        if mes.mes == 12:
            lancar("entrada", 290000, _no_mes(mes, 18), "Salário", "13º salário (2ª parcela)")
        if sorteio.random() < 0.35:
            lancar("entrada", sorteio.randint(40000, 120000), _no_mes(mes, 21), "Renda extra",
                   "Freela de design")  # fmt: skip

        # Contas fixas da casa
        lancar("saida", 115000, _no_mes(mes, 10), "Aluguel", "Aluguel do apartamento", repetir=True)
        lancar("saida", 32000, _no_mes(mes, 10), "Condomínio", "Condomínio", repetir=True)
        lancar("saida", 9990, _no_mes(mes, 20), "Internet", "Internet fibra", repetir=True)
        lancar("saida", sorteio.randint(5500, 8900), _no_mes(mes, 15), "Água", "Conta de água")
        lancar("saida", sorteio.randint(9500, 17500), _no_mes(mes, 12), "Luz", "Conta de luz")
        if indice % 2 == 0:
            lancar("saida", 11500, _no_mes(mes, 7), "Gás", "Botijão de gás")

        # Estudo e saúde
        lancar("saida", 58900, _no_mes(mes, 8), "Faculdade", "Mensalidade da faculdade",
               repetir=True)  # fmt: skip
        lancar("saida", 10990, _no_mes(mes, 2), "Academia", "Academia", True, repetir=True)
        if sorteio.random() < 0.6:
            lancar("saida", sorteio.randint(2500, 9000), _no_mes(mes, 13), "Farmácia", "Farmácia",
                   True)  # fmt: skip
        if indice % 4 == 1:
            lancar("saida", 18000, _no_mes(mes, 16), "Consultas", "Dentista")
        if indice % 3 == 0:
            lancar("saida", sorteio.randint(4000, 12000), _no_mes(mes, 24), "Cursos e livros",
                   "Livros da faculdade", True)  # fmt: skip

        # Assinaturas (no cartão)
        lancar("saida", 3990, _no_mes(mes, 9), "Streaming", "Streaming de filmes", True,
               repetir=True)  # fmt: skip
        lancar("saida", 2190, _no_mes(mes, 9), "Música", "Streaming de música", True, repetir=True)
        lancar("saida", 4990, _no_mes(mes, 11), "Celular", "Plano do celular", True, repetir=True)

        # Compras da semana e o resto do dia a dia
        for dia_compra in (4, 11, 18, 25):
            lancar("saida", sorteio.randint(11000, 19000), _no_mes(mes, dia_compra),
                   "Compras da semana", "Compras da semana", True)  # fmt: skip
        for dia_compra in (7, 21):
            lancar("saida", sorteio.randint(1800, 4500), _no_mes(mes, dia_compra),
                   "Feira e padaria", "Feira e padaria")  # fmt: skip
        lancar("saida", 17600, _no_mes(mes, 3), "Ônibus e metrô", "Recarga do cartão de transporte")
        for _ in range(sorteio.randint(1, 3)):
            lancar("saida", sorteio.randint(1500, 3800), _no_mes(mes, sorteio.randint(1, 28)),
                   "Aplicativo", "Corrida de aplicativo", True)  # fmt: skip
        for _ in range(2):
            lancar("saida", sorteio.randint(3500, 9500), _no_mes(mes, sorteio.randint(6, 27)),
                   "Restaurantes", "Restaurante", True)  # fmt: skip
        if sorteio.random() < 0.7:
            lancar("saida", sorteio.randint(4000, 14000), _no_mes(mes, 23), "Cinema e shows",
                   "Cinema com amigos", True)  # fmt: skip
        if indice == 7:
            lancar("saida", 68000, _no_mes(mes, 14), "Viagens", "Viagem de fim de semana", True)

        # Guardar para a viagem: transferência para a poupança
        if _no_mes(mes, 6) <= dia:
            lancamentos.salvar(
                sessao,
                {"tipo": "transferencia", "valor": "200,00", "descricao": "Guardar para a viagem",
                 "data": _no_mes(mes, 6).isoformat(), "conta_id": str(conta.id),
                 "conta_destino_id": str(poupanca.id), "pago": "1"},
            )  # fmt: skip

        # Notebook parcelado no cartão, há 4 meses
        if indice == len(meses) - 5:
            lancar("saida", 359000, _no_mes(mes, 15), "Cursos e livros", "Notebook (faculdade)",
                   True, repeticao="parcelado", parcelas="10")  # fmt: skip

        fatura = cartoes.obter_fatura(sessao, cartao, mes)
        restante = cartoes.resumo(sessao, fatura, dia).restante
        if restante and fatura.data_vencimento <= dia:
            cartoes.pagar(
                sessao,
                fatura,
                {"valor": _valor(restante), "data": fatura.data_vencimento.isoformat(),
                 "conta_id": str(conta.id)},
            )  # fmt: skip

    for nome, limite in (("Mercado", "800,00"), ("Lazer", "250,00"), ("Restaurantes", "200,00"),
                         ("Transporte", "300,00")):  # fmt: skip
        orcamentos.definir(
            sessao, sessao.get(Categoria, categoria[nome]), meses[0], {"limite": limite}
        )
    return conta.id


def _precos(sorteio, preco: Decimal, inicio: date, dia: date) -> dict[date, Decimal]:
    caminho, atual = {}, inicio
    while atual <= dia:
        if atual.weekday() < 5:
            preco = (preco * (1 + Decimal(sorteio.randint(-130, 140)) / 10000)).quantize(
                Decimal("0.01")
            )
            caminho[atual] = preco
        atual += timedelta(days=1)
    return caminho


def _preco_em(caminho: dict[date, Decimal], dia: date) -> Decimal:
    return caminho[max(d for d in caminho if d <= dia)]


def _investimentos(sessao, sorteio, meses: list[Competencia], dia: date, conta_id: int) -> None:
    inicio = meses[0].primeiro_dia
    dias_aporte = [_no_mes(mes, 6) for mes in meses[1:] if _no_mes(mes, 6) <= dia]

    # Renda fixa: posição de 12 meses atrás e aportes mensais saindo da conta.
    fixa = {}
    for ticker, nome, classe, indexador, taxa, vencimento, reserva, inicial in RENDA_FIXA:
        dados = {"ticker": ticker, "nome": nome, "classe": classe, "indexador": indexador,
                 "vencimento": vencimento}  # fmt: skip
        if taxa:
            dados["taxa"] = taxa
        if reserva:
            dados["reserva_emergencia"] = "1"
        fixa[ticker] = ativos.salvar(sessao, dados)
        if inicial:
            operacoes.salvar(
                sessao,
                {"ativo_id": str(fixa[ticker].id), "tipo": "posicao_inicial",
                 "data": inicio.isoformat(), "quantidade": "1", "preco_unitario": inicial},
            )  # fmt: skip
    rodizio = list(APORTES_RF)
    for numero, data in enumerate(dias_aporte):
        opcoes = rodizio if numero >= 4 else rodizio[:4]
        ticker, valor = opcoes[numero % len(opcoes)]
        operacoes.salvar(
            sessao,
            {"ativo_id": str(fixa[ticker].id), "tipo": "compra", "data": data.isoformat(),
             "quantidade": "1", "preco_unitario": valor, "conta_id": str(conta_id)},
        )  # fmt: skip

    # Renda variável: cotações simuladas, compras pequenas e proventos.
    for ticker, nome, classe, setor, inicial, preco, provento, tipo, compra in CARTEIRA:
        ativo = ativos.salvar(
            sessao, {"ticker": ticker, "nome": nome, "classe": classe, "setor": setor}
        )
        caminho = _precos(sorteio, Decimal(preco), inicio, dia)
        sessao.add_all(
            Cotacao(ativo_id=ativo.id, data=d, fechamento=p, fonte="demonstração")
            for d, p in caminho.items()
        )
        operacoes.salvar(
            sessao,
            {"ativo_id": str(ativo.id), "tipo": "posicao_inicial", "data": inicio.isoformat(),
             "quantidade": str(inicial), "preco_unitario": preco.replace(".", ",")},
        )  # fmt: skip
        lotes = [(inicio, inicial)]
        if compra:
            # Fundos imobiliários todo mês; ações e ETF a cada dois meses.
            for numero, data in enumerate(dias_aporte):
                if classe != "fii" and numero % 2:
                    continue
                operacoes.salvar(
                    sessao,
                    {"ativo_id": str(ativo.id), "tipo": "compra", "data": data.isoformat(),
                     "quantidade": str(compra),
                     "preco_unitario": str(_preco_em(caminho, data)).replace(".", ","),
                     "taxas": "0,00", "conta_id": str(conta_id)},
                )  # fmt: skip
                lotes.append((data, compra))
        if ticker == "SANE3" and len(meses) > 8:
            # Uma venda para o resultado realizado ter o que mostrar.
            venda = _no_mes(meses[8], 12)
            operacoes.salvar(
                sessao,
                {"ativo_id": str(ativo.id), "tipo": "venda", "data": venda.isoformat(),
                 "quantidade": "8",
                 "preco_unitario": str(_preco_em(caminho, venda)).replace(".", ","),
                 "conta_id": str(conta_id)},
            )  # fmt: skip
            lotes.append((venda, -8))
        if provento is None:
            continue
        tipo_provento = TipoProvento(tipo)
        pagamentos = meses if classe == "fii" else meses[2::3]
        for mes in pagamentos:
            data_com, pagamento = _no_mes(mes, 15), _no_mes(mes, 25)
            if data_com >= dia:
                continue
            anuncio = ProventoAnunciado(
                ativo_id=ativo.id, tipo=tipo_provento, data_com=data_com,
                data_pagamento=pagamento, valor_por_unidade=Decimal(provento),
                fonte="demonstração",
            )  # fmt: skip
            sessao.add(anuncio)
            if pagamento < dia:
                quantidade = sum(q for d, q in lotes if d <= data_com)
                salva = operacoes.salvar(
                    sessao,
                    {"ativo_id": str(ativo.id), "tipo": tipo_provento.value,
                     "data": pagamento.isoformat(), "quantidade": str(quantidade),
                     "valor": _valor(int(Decimal(provento) * quantidade * 100)),
                     "conta_id": str(conta_id)},
                )  # fmt: skip
                anuncio.operacao_id = salva.id

    _indices(sorteio, sessao, inicio, meses, dia)


def _indices(sorteio, sessao, inicio: date, meses: list[Competencia], dia: date) -> None:
    atual, ibovespa = inicio, Decimal(125000)
    while atual <= dia:
        if atual.weekday() < 5:
            ibovespa = (ibovespa * (1 + Decimal(sorteio.randint(-120, 130)) / 10000)).quantize(
                Decimal("0.01")
            )
            for serie, valor in (
                ("cdi", Decimal("0.0530")),
                ("selic", Decimal("0.0530")),
                ("selic_meta", Decimal("14.25")),
                ("ibovespa", ibovespa),
            ):
                sessao.add(IndiceMacro(serie=serie, data=atual, valor=valor, fonte="demonstração"))
        atual += timedelta(days=1)
    for mes in meses:
        if mes.primeiro_dia <= dia:
            valor = Decimal(sorteio.randint(10, 55)) / 100
            sessao.add(
                IndiceMacro(serie="ipca", data=mes.primeiro_dia, valor=valor, fonte="demonstração")
            )


def _tesouro(sessao: Session, dia: date) -> None:
    for tipo, vencimento, taxa, preco in (
        ("Tesouro Selic", date(2029, 3, 1), "0.06", "17890.40"),
        ("Tesouro Selic", date(2031, 3, 1), "0.10", "17652.12"),
        ("Tesouro IPCA+", date(2029, 5, 15), "7.62", "3811.20"),
        ("Tesouro IPCA+", date(2035, 5, 15), "7.21", "2504.18"),
        ("Tesouro IPCA+ com Juros Semestrais", date(2040, 8, 15), "7.05", "4187.55"),
        ("Tesouro Prefixado", date(2029, 1, 1), "13.48", "731.90"),
        ("Tesouro Prefixado", date(2032, 1, 1), "13.85", "478.33"),
        ("Tesouro Educa+", date(2035, 12, 15), "7.36", "2910.60"),
        ("Tesouro Renda+ Aposentadoria Extra", date(2059, 12, 15), "7.12", "1021.47"),
    ):
        sessao.add(
            TituloTesouro(
                tipo=tipo, vencimento=vencimento, data_base=dia, taxa_compra=Decimal(taxa),
                taxa_venda=Decimal(taxa), pu_compra=Decimal(preco), pu_venda=Decimal(preco),
            )
        )  # fmt: skip


# Perfil conservador: mais renda fixa, renda variável pequena e espalhada.
SUGESTAO_CONSERVADOR = {
    "renda_fixa": (72, 5), "acoes": (10, 3), "fiis": (13, 3), "exterior": (5, 3),
    "cripto": (0, 1), "outros": (0, 2),
}  # fmt: skip


def _analise(sessao: Session) -> None:
    metas = {f"alvo-{g}": str(a) for g, (a, _) in SUGESTAO_CONSERVADOR.items()}
    metas |= {f"tolerancia-{g}": str(t) for g, (_, t) in SUGESTAO_CONSERVADOR.items()}
    alocacao.salvar_metas(sessao, metas)
    regras.gravar(
        sessao,
        regras.Regras(
            limite_ativo_pct=Decimal(10), limite_etf_pct=Decimal(8), limite_setor_pct=Decimal(10),
            limite_tipo_fii_pct=Decimal(10), papel_max_pct_fiis=Decimal(70),
            cripto_teto_pct=Decimal(0), dy_min_acoes=Decimal(4), dy_min_fiis=Decimal(7),
            setores_excluidos=["Varejo", "Transporte aéreo", "Construção"],
            reserva_primeiro=True,
        ),
    )  # fmt: skip
    objetivos.salvar_premissas(
        sessao,
        {"premissa_retorno_aa": "10", "premissa_yield": "8", "aporte_mensal": "3.300,00",
         "reserva_meses": "6"},
    )  # fmt: skip
    proventos.definir_meta(sessao, 100000)
    hoje_ = hoje()
    objetivos.salvar(
        sessao,
        {"nome": "Entrada do apartamento", "valor_alvo": "120.000,00",
         "prazo": date(hoje_.year + 4, 1, 1).isoformat(), "aporte_mensal": "2.000,00"},
    )  # fmt: skip
    objetivos.salvar(
        sessao,
        {"nome": "Independência financeira", "valor_alvo": "900.000,00",
         "prazo": date(hoje_.year + 20, 1, 1).isoformat(), "aporte_mensal": "1.300,00"},
    )  # fmt: skip
    mercado.definir_automatico(sessao, False)
    assistente.encerrar(sessao)


def pasta_demo(settings: Settings) -> Path:
    return settings.data_dir / "demo"


def settings_demo(settings: Settings) -> Settings:
    """Mesma configuração, com os dados na pasta de demonstração e sem token de mercado."""
    return Settings(
        data_dir=pasta_demo(settings),
        porta=settings.porta + 1,
        nivel_log=settings.nivel_log,
        modo_demo=True,
        brapi_token=None,
    )


def gerar(settings: Settings, dia: date | None = None) -> Settings:
    """Recria o banco de demonstração. Só apaga arquivos dentro da pasta `demo`."""
    demo = settings_demo(settings)
    demo.garantir_pastas()
    for nome in ARQUIVOS_DO_BANCO:
        (demo.data_dir / nome).unlink(missing_ok=True)
    aplicar_migracoes(demo.database_url)
    dia = dia or hoje()
    meses = meses_ate(Competencia.de_data(dia), 12)
    sorteio = random.Random(SEMENTE)
    engine = criar_engine(demo.database_url)
    try:
        with criar_fabrica_sessao(engine)() as sessao:
            conta_id = _financas(sessao, sorteio, meses, dia)
            _investimentos(sessao, sorteio, meses, dia, conta_id)
            _tesouro(sessao, dia)
            _analise(sessao)
            sessao.commit()
    finally:
        engine.dispose()
    return demo
