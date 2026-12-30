#!/usr/bin/env python3
"""Teste de cobertura da Aviasales Data API (10 rotas x 3 meses).

A chave é lida de TRAVELPAYOUTS_TOKEN ou digitada sem aparecer na tela.
Ela vai só no cabeçalho X-Access-Token; não é impressa nem gravada.
"""
import getpass
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

BASE = "https://api.travelpayouts.com"
ROTAS = ["GRU-LIS", "GRU-MXP", "GRU-MAD", "GRU-CDG", "GRU-FCO",
         "FOR-LIS", "GIG-LIS", "GRU-OPO", "SSA-LIS", "GRU-BCN"]
MESES = ["2027-02", "2027-05", "2027-09"]
MERCADOS = ["br", "it", "pt"]
SITE = "https://www.aviasales.com"
SAIDA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "resultado_cobertura")


def chamar(caminho, params, token):
    """Devolve (json, erro). O erro nunca contém a chave."""
    url = BASE + caminho + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"X-Access-Token": token})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            corpo = json.load(r)
    except urllib.error.HTTPError as e:
        texto = e.read(300).decode("utf-8", "replace")
        return None, f"HTTP {e.code}: {texto}".replace(token, "***")
    except Exception as e:
        return None, f"{type(e).__name__}: {e}".replace(token, "***")
    if not isinstance(corpo, dict) or corpo.get("success") is False:
        return None, ("resposta sem sucesso: " + str(corpo)[:300]).replace(token, "***")
    return corpo, None


def idade_horas(texto, agora):
    if not texto:
        return None
    try:
        d = datetime.fromisoformat(str(texto).replace("Z", "+00:00"))
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)  # a documentação diz UTC
    return round((agora - d).total_seconds() / 3600, 1)


def consultar_v3(rota, mes, mercado, token):
    """prices_for_dates: aceita market e devolve link. Parâmetros NÃO conferidos na documentação lida."""
    origem, destino = rota.split("-")
    corpo, erro = chamar("/aviasales/v3/prices_for_dates", {
        "origin": origem, "destination": destino,
        "departure_at": mes, "return_at": mes, "one_way": "false",
        "currency": "brl", "market": mercado, "sorting": "price", "limit": 30,
    }, token)
    if erro:
        return {"erro": erro}
    # ida e volta: só conta item que traz data de volta
    itens = [i for i in corpo.get("data") or [] if i.get("price") and i.get("return_at")]
    if not itens:
        bruto = corpo.get("data") or []
        r = {"preco": None}
        if bruto:
            r["campos_recebidos"] = sorted(bruto[0])
        return r
    m = min(itens, key=lambda i: i["price"])
    link = m.get("link")
    return {
        "preco": m["price"],
        "moeda": (corpo.get("currency") or "não informada").lower(),
        "ida": str(m.get("departure_at"))[:10],
        "volta": str(m.get("return_at"))[:10],
        "link": (SITE + link if link and link.startswith("/") else link) or None,
        "campos_recebidos": sorted(m),
    }


def consultar_v2(rota, mes, token, agora):
    """latest: documentado; traz found_at (idade do preço). Não tem market nem link."""
    origem, destino = rota.split("-")
    corpo, erro = chamar("/v2/prices/latest", {
        "origin": origem, "destination": destino, "currency": "brl",
        "period_type": "month", "beginning_of_period": mes + "-01",
        "one_way": "false", "trip_class": 0, "sorting": "price", "limit": 1000,
    }, token)
    if erro:
        return {"erro": erro}
    itens = [i for i in corpo.get("data") or []
             if i.get("value") and i.get("return_date")
             and i.get("trip_class", 0) == 0
             and str(i.get("depart_date", "")).startswith(mes)]
    if not itens:
        return {"preco": None}
    m = min(itens, key=lambda i: i["value"])
    idades = [h for h in (idade_horas(i.get("found_at"), agora) for i in itens) if h is not None]
    return {
        "preco": m["value"],
        "moeda": (corpo.get("currency") or "brl (pedida; resposta não informa)").lower(),
        "ida": m.get("depart_date"),
        "volta": m.get("return_date"),
        "idade_h": idade_horas(m.get("found_at"), agora),
        "idade_mais_nova_h": min(idades) if idades else None,
    }


def resumir(linhas):
    total = len(linhas)
    tem = lambda r: r.get("preco") is not None
    por_fonte = {f"v3_{m}": sum(tem(l["v3"][m]) for l in linhas) for m in MERCADOS}
    por_fonte["v2_latest"] = sum(tem(l["v2"]) for l in linhas)
    com_br = sum(tem(l["v3"]["br"]) or tem(l["v2"]) for l in linhas)
    idades = sorted(l["v2"]["idade_h"] for l in linhas if l["v2"].get("idade_h") is not None)
    moedas = sorted({r["moeda"] for l in linhas for r in [*l["v3"].values(), l["v2"]] if "moeda" in r})
    com_link = sum(any(r.get("link") for r in l["v3"].values()) for l in linhas)
    erros = [r["erro"] for l in linhas for r in [*l["v3"].values(), l["v2"]] if "erro" in r]
    pct = round(100 * com_br / total, 1) if total else 0.0
    exemplos = []
    for l in linhas:
        r = l["v3"]["br"] if tem(l["v3"]["br"]) else l["v2"]
        if tem(r) and l["rota"] not in {e["rota"] for e in exemplos}:
            exemplos.append({"rota": l["rota"], "mes": l["mes"], **{
                k: r.get(k) for k in ("preco", "moeda", "ida", "volta", "idade_h", "link")}})
        if len(exemplos) == 3:
            break
    if erros and len(erros) == total * (len(MERCADOS) + 1):
        veredito = "TESTE INVÁLIDO: todas as chamadas falharam"
    elif pct >= 70:
        veredito = "seguir com a Aviasales"
    else:
        veredito = "abaixo de 70%: reportar, sem trocar de fonte"
    return {
        "combinacoes": total,
        "com_preco_brasil": com_br,
        "percentual": pct,
        "veredito": veredito,
        "com_preco_por_fonte": por_fonte,
        "com_link": com_link,
        "moedas": moedas,
        "idade_horas": {"n": len(idades), "min": idades[0], "mediana": idades[len(idades) // 2],
                        "max": idades[-1]} if idades else None,
        "erros": {"total": len(erros), "exemplos": sorted(set(erros))[:5]},
        "exemplos": exemplos,
    }


def main():
    token = os.environ.get("TRAVELPAYOUTS_TOKEN") or ""
    if not token:
        if not sys.stdin.isatty():
            sys.exit("Rode num terminal para digitar a chave.")
        token = getpass.getpass("Chave da API (não aparece ao colar; Enter no fim): ")
    token = token.strip()
    if not token:
        sys.exit("Sem chave; nada foi consultado.")
    agora = datetime.now(timezone.utc)
    linhas = []
    for rota in ROTAS:
        for mes in MESES:
            v3 = {}
            for mercado in MERCADOS:
                v3[mercado] = consultar_v3(rota, mes, mercado, token)
                time.sleep(0.4)
            v2 = consultar_v2(rota, mes, token, agora)
            time.sleep(0.4)
            linhas.append({"rota": rota, "mes": mes, "v3": v3, "v2": v2})
            erros = [r["erro"] for r in [*v3.values(), v2] if "erro" in r]
            if any(e.startswith("HTTP 401") for e in erros):
                sys.exit("A API recusou a chave (401). Nada foi gravado.")
            achou = v3["br"].get("preco") or v2.get("preco")
            print(f"{len(linhas):2}/30 {rota} {mes}: {'preço' if achou else 'sem preço'}"
                  f"{f' ({len(erros)} erro(s))' if erros else ''}", flush=True)
    resumo = resumir(linhas)
    texto = json.dumps({"coletado_em_utc": agora.isoformat(), "resumo": resumo,
                        "combinacoes": linhas}, ensure_ascii=False, indent=1)
    texto = texto.replace(token, "***")  # garantia extra: a chave nunca vai para o arquivo
    with open(SAIDA + ".json", "w", encoding="utf-8") as f:
        f.write(texto)
    print(f"\n{resumo['com_preco_brasil']}/30 com preço ({resumo['percentual']}%) — {resumo['veredito']}")
    print("Resultado gravado em", SAIDA + ".json")


if __name__ == "__main__":
    main()
