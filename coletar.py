#!/usr/bin/env python3
"""Coleta preços reais em cache da Aviasales Data API e grava precos.js.

A chave vem de TRAVELPAYOUTS_TOKEN. Ela nunca é impressa nem gravada.
"""
import datetime
import json
import os
import sys
import threading
import time
import urllib.parse

sys.dont_write_bytecode = True
from cobertura import BASE, SITE, chamar, idade_horas  # noqa: E402

MESES = ["2027-02", "2027-03", "2027-04", "2027-05", "2027-06", "2027-09"]
# Volta em outro mês: até 120 dias depois da ida. Sai da mesma resposta da API, sem chamadas extras.
ESTADIA_MAXIMA = 120
BRASIL = ("GRU", "GIG", "FOR", "REC", "SSA", "BSB")
EUROPA = ("LIS", "MXP", "MAD", "CDG", "FCO")
ROTAS = [(b, e) for b in BRASIL for e in EUROPA] + [(e, b) for b in BRASIL for e in EUROPA]
MERCADOS = ("br", "it", "pt")
PASTA = os.path.dirname(os.path.abspath(__file__))


def idade_do_link(link, agora):
    """Dias desde a data search_date=DDMMAAAA que vem no link, ou None."""
    consulta = urllib.parse.parse_qs(urllib.parse.urlparse(link).query)
    try:
        data = datetime.datetime.strptime(consulta["search_date"][0], "%d%m%Y").date()
    except (KeyError, IndexError, ValueError):
        return None
    return max((agora.date() - data).days, 0)


def no_mes(ida, volta, mes):
    return ida.startswith(mes) and volta.startswith(mes)

# Limites para a coleta nunca ficar presa (o workflow tem os seus por cima).
LIMITE_CHAMADA = 20        # segundos por tentativa, contando a resposta inteira
TENTATIVAS = 2             # por consulta
LIMITE_COLETA = 22 * 60    # segundos para a coleta toda
MAX_FALHAS_SEGUIDAS = 10   # rotas-mês seguidas sem nenhuma resposta


def ida_no_mes(ida, volta, mes):
    """Ida no mês pedido; a volta pode cair em outro mês, até ESTADIA_MAXIMA dias depois."""
    try:
        estadia = (datetime.date.fromisoformat(volta[:10]) - datetime.date.fromisoformat(ida[:10])).days
    except ValueError:
        return False
    return ida.startswith(mes) and 0 <= estadia <= ESTADIA_MAXIMA


def chamar_limitado(caminho, params, token):
    """chamar() com prazo total por tentativa. Devolve (json, erro)."""
    for tentativa in range(TENTATIVAS):
        resposta = []
        fio = threading.Thread(
            target=lambda r=resposta: r.append(chamar(caminho, params, token)), daemon=True)
        fio.start()
        fio.join(LIMITE_CHAMADA)
        corpo, erro = resposta[0] if resposta else (
            None, "sem resposta em {}s".format(LIMITE_CHAMADA))
        if not erro or "401" in str(erro):
            break
        if tentativa + 1 < TENTATIVAS:
            time.sleep(2)
    return corpo, erro


def busca_v3(origem, destino, mes, token, agora):
    """Menor preço com link entre os mercados consultados."""
    achados, erros = [], []
    # Origem na Europa: market it/pt primeiro; br só se nenhum deles trouxer preço.
    europa = origem in EUROPA
    for mercado in (("it", "pt", "br") if europa else MERCADOS):
        if europa and mercado == "br" and achados:
            break
        corpo, erro = chamar_limitado("/aviasales/v3/prices_for_dates", {
            "origin": origem, "destination": destino,
            "departure_at": mes, "return_at": mes, "one_way": "false",
            "currency": "brl", "market": mercado, "sorting": "price", "limit": 30,
        }, token)
        time.sleep(0.4)
        if erro:
            erros.append(erro)
            continue
        moeda = str(corpo.get("currency") or "").upper()
        for item in corpo.get("data") or []:
            ida = str(item.get("departure_at") or "")[:10]
            volta = str(item.get("return_at") or "")[:10]
            link = str(item.get("link") or "")
            if not (item.get("price") and moeda and no_mes(ida, volta, mes) and link.startswith("/")):
                continue
            achados.append({
                "valor": item["price"], "moeda": moeda, "ida": ida, "volta": volta,
                "link": SITE + link, "tipo_link": "oferta", "mercado": mercado,
                "idade_dias": idade_do_link(link, agora),
            })
    return achados, erros


def busca_v2(origem, destino, mes, token, agora):
    """Reserva quando a v3 não tem preço: não traz link da oferta."""
    corpo, erro = chamar_limitado("/v2/prices/latest", {
        "origin": origem, "destination": destino, "currency": "brl",
        "period_type": "month", "beginning_of_period": mes + "-01",
        "one_way": "false", "trip_class": 0, "sorting": "price", "limit": 1000,
    }, token)
    time.sleep(0.4)
    if erro:
        return [], [erro]
    moeda = str(corpo.get("currency") or "brl").upper()
    achados = []
    for item in corpo.get("data") or []:
        ida = str(item.get("depart_date") or "")
        volta = str(item.get("return_date") or "")
        if not (item.get("value") and item.get("trip_class") == 0 and ida_no_mes(ida, volta, mes)):
            continue
        horas = idade_horas(item.get("found_at"), agora)
        # Formato de busca do site: origem + DDMM da ida + destino + DDMM da volta + 1 adulto.
        busca = "{}/search/{}{}{}{}{}{}1".format(
            SITE, origem, ida[8:10], ida[5:7], destino, volta[8:10], volta[5:7])
        achados.append({
            "valor": item["value"], "moeda": moeda, "ida": ida, "volta": volta,
            "link": busca, "tipo_link": "busca", "mercado": None,
            "idade_dias": None if horas is None else max(int(horas // 24), 0),
        })
    return achados, []


def com_marcador(link, marcador):
    """Acrescenta o código de afiliado (marker) ao link, se houver."""
    if not marcador:
        return link
    return link + ("&" if "?" in link else "?") + urllib.parse.urlencode({"marker": marcador})


def le_historico():
    caminho = os.path.join(PASTA, "historico.json")
    if not os.path.exists(caminho):
        return []
    try:
        with open(caminho, encoding="utf-8") as arquivo:
            historico = json.load(arquivo)
        if not isinstance(historico, list):
            raise ValueError("não é uma lista")
    except (OSError, ValueError) as erro:
        sys.exit("historico.json ilegível ({}). Nada foi alterado; renomeie ou conserte o arquivo.".format(erro))
    return historico


def grava(nome, texto):
    # grava em arquivo temporário e troca, para não deixar arquivo pela metade
    caminho = os.path.join(PASTA, nome)
    with open(caminho + ".tmp", "w", encoding="utf-8") as arquivo:
        arquivo.write(texto)
    os.replace(caminho + ".tmp", caminho)


def combina(v3, v2):
    """Uma opção por par de datas (ida, volta): ofertas v3 (a mais barata) têm prioridade."""
    pares = {}
    for lista in (v3, v2):
        ja = set(pares)
        for a in sorted(lista, key=lambda a: a["valor"]):
            chave = (str(a["ida"])[:10], str(a["volta"])[:10])
            if chave not in ja:
                pares.setdefault(chave, a)
    return sorted(pares.values(), key=lambda a: (str(a["ida"]), str(a["volta"])))


def main():
    token = os.environ.get("TRAVELPAYOUTS_TOKEN", "").strip()
    if not token:
        sys.exit("Defina a variável TRAVELPAYOUTS_TOKEN antes de rodar.")
    marcador = os.environ.get("TRAVELPAYOUTS_MARKER", "").strip()
    agora = datetime.datetime.now(datetime.timezone.utc)
    meses, falhas = {}, 0
    total, n, seguidas = len(MESES) * len(ROTAS), 0, 0
    com_erro = []
    inicio = time.monotonic()
    print("Coletando {} rotas-mês...".format(total), flush=True)
    for mes in MESES:
        rotas = meses[mes] = []
        for origem, destino in ROTAS:
            nome = origem + "-" + destino
            rotulo = nome + " " + mes
            n += 1
            decorrido = time.monotonic() - inicio
            if decorrido > LIMITE_COLETA:
                sys.exit("A coleta passou de {} min (parou em {}/{}). precos.js não foi alterado.".format(
                    LIMITE_COLETA // 60, n - 1, total))
            print("[{}/{}] {} ({:.0f}s)".format(n, total, rotulo, decorrido), flush=True)
            achados_v3, erros = busca_v3(origem, destino, mes, token, agora)
            achados_v2, erros_v2 = busca_v2(origem, destino, mes, token, agora)
            erros += erros_v2
            opcoes = combina(achados_v3, achados_v2)
            # Melhor preço do mês (e histórico e alertas): só ida e volta dentro do mês.
            mesmos = [o for o in opcoes if o["volta"].startswith(mes)]
            ofertas = [o for o in mesmos if o["tipo_link"] == "oferta"]
            preco = min(ofertas or mesmos, key=lambda a: a["valor"]) if mesmos else None
            for erro in sorted(set(str(e) for e in erros)):
                print("  {}: erro {}".format(rotulo, erro.replace(token, "***")))
            if any("401" in str(e) for e in erros):
                sys.exit("A API recusou a chave (401). precos.js não foi alterado.")
            if erros:
                com_erro.append(rotulo)
            if preco is None and erros:
                falhas += 1
                seguidas += 1
                if seguidas >= MAX_FALHAS_SEGUIDAS:
                    sys.exit("{} rotas-mês seguidas falharam: API indisponível ou limitando. "
                             "precos.js não foi alterado.".format(seguidas))
            else:
                seguidas = 0
            for opcao in opcoes:
                opcao["link"] = com_marcador(opcao["link"], marcador)
            rotas.append({"rota": nome, "preco": preco, "opcoes": opcoes, "falhou": preco is None and bool(erros)})
            if preco:
                print("{}: {} {} ({} a {})".format(
                    rotulo, preco["moeda"], preco["valor"], preco["ida"], preco["volta"]))
            else:
                print("{}: sem preço".format(rotulo))

    print("Consultas terminadas em {:.0f}s.".format(time.monotonic() - inicio))
    if com_erro:
        print("Rotas-mês com consulta que falhou ({}): {}".format(len(com_erro), ", ".join(com_erro)))
    if falhas == total:
        sys.exit("Todas as consultas falharam. precos.js não foi alterado.")
    coleta = agora.isoformat(timespec="seconds")
    historico = le_historico()
    historico += [{"data": coleta, "mes": mes, "rota": r["rota"], "preco": r["preco"]["valor"],
                   "moeda": r["preco"]["moeda"], "idade_dias": r["preco"]["idade_dias"]}
                  for mes, rotas in meses.items() for r in rotas if r["preco"]]
    grava("historico.json", json.dumps(historico, ensure_ascii=False, indent=1).replace(token, "***") + "\n")
    # o histórico vai também dentro de precos.js: a página aberta por file:// não lê JSON
    dados = {"coletado_em_utc": coleta, "meses": meses, "historico": historico}
    texto = "window.PRECOS = " + json.dumps(dados, ensure_ascii=False, separators=(",", ":")) + ";\n"
    grava("precos.js", texto.replace(token, "***"))
    por_mes = {mes: sum(1 for r in rotas if r["preco"]) for mes, rotas in meses.items()}
    print("\nGravado precos.js: {} de {} combinações rota-mês com preço.".format(
        sum(por_mes.values()), len(MESES) * len(ROTAS)))
    print("Por mês: " + ", ".join("{} {}/{}".format(m, n, len(ROTAS)) for m, n in por_mes.items()))
    if not marcador:
        print("Aviso: sem TRAVELPAYOUTS_MARKER, os links não geram comissão para você.")


if __name__ == "__main__":
    main()
