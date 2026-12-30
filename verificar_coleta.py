"""Barra o commit se a coleta veio ruim. Uso: verificar_coleta.py precos_anterior.js"""
import json
import os
import sys
from pathlib import Path

MAX_FALHAS = 0.10  # no maximo 10% das rotas/mes com erro da API
MIN_MANTIDOS = 0.70  # pelo menos 70% da quantidade de precos da coleta anterior


def ler(caminho):
    texto = Path(caminho).read_text(encoding="utf-8").strip()
    dados = json.loads(texto.removeprefix("window.PRECOS = ").removesuffix(";"))
    return [rota for rotas in dados["meses"].values() for rota in rotas]


def com_preco(rotas):
    return sum(1 for r in rotas if r.get("preco"))


pasta = Path(__file__).resolve().parent
novas = ler(pasta / "precos.js")
antes = com_preco(ler(sys.argv[1]))
agora = com_preco(novas)
falhas = sum(1 for r in novas if r.get("falhou"))
print(f"Com preco: {agora} (antes: {antes}). Com falha: {falhas} de {len(novas)}.")

erros = []
if falhas > MAX_FALHAS * len(novas):
    erros.append("falhas demais na API")
if agora == 0 or agora < MIN_MANTIDOS * antes:
    erros.append("queda grande na quantidade de precos")

marcador = os.environ.get("TRAVELPAYOUTS_MARKER", "").strip()
links = [o["link"] for r in novas for o in r.get("opcoes", []) if o.get("link")]
if not marcador or any(f"marker={marcador}" not in link for link in links):
    erros.append("link sem o marker de afiliado")

token = os.environ.get("TRAVELPAYOUTS_TOKEN", "").strip()
for nome in ("precos.js", "historico.json"):
    if token and token in (pasta / nome).read_text(encoding="utf-8"):
        erros.append(f"a chave apareceu em {nome}")

if erros:
    sys.exit("Coleta recusada, nada sera gravado no repositorio: " + "; ".join(erros))
print("Coleta aprovada.")
