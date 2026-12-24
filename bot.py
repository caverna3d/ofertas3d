#!/usr/bin/env python3
"""
Robô de Ofertas 3D
------------------
Procura ofertas de itens de impressão 3D (Mercado Livre, Shopee e ofertas
manuais de qualquer loja), escolhe as melhores, coloca seu link de afiliado
e posta num canal do Telegram com um botão "Mandar no WhatsApp".

Uso:
  python bot.py            -> roda normal (posta no Telegram)
  python bot.py --teste    -> só mostra na tela o que postaria, sem enviar
"""

import hashlib
import html
import json
import math
import random
import os
import re
import sys
import time
import unicodedata
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
import yaml

PASTA = Path(__file__).resolve().parent
FUSO = ZoneInfo("America/Araguaina")
AGORA = datetime.now(FUSO)
HOJE = AGORA.strftime("%Y-%m-%d")
TESTE = "--teste" in sys.argv
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

SESSAO = requests.Session()
SESSAO.headers.update({"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9"})


# ---------------------------------------------------------------- utilidades
def log(*a):
    print(f"[{AGORA:%H:%M}]", *a, flush=True)


def carregar_yaml(nome, padrao):
    p = PASTA / nome
    if not p.exists():
        return padrao
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f) or padrao


def sem_acento(t):
    t = unicodedata.normalize("NFKD", t or "")
    return "".join(c for c in t if not unicodedata.combining(c)).lower()


def reais(v):
    s = f"{v:,.2f}"
    return "R$ " + s.replace(",", "X").replace(".", ",").replace("X", ".")


def num(txt):
    """'1.299' + '90' -> 1299.90"""
    if txt is None:
        return None
    txt = re.sub(r"[^\d,\.]", "", str(txt))
    if not txt:
        return None
    if "," in txt:
        txt = txt.replace(".", "").replace(",", ".")
    else:
        txt = txt.replace(".", "")
    try:
        return float(txt)
    except ValueError:
        return None


def nota_num(txt):
    """'4.9' ou '4,9' -> 4.9 (nota de 0 a 5)"""
    m = re.search(r"\d+(?:[\.,]\d+)?", str(txt or ""))
    if not m:
        return None
    v = float(m.group(0).replace(",", "."))
    return v if 0 < v <= 5 else None


# ---------------------------------------------------------------- estado
def carregar_estado():
    p = PASTA / "estado.json"
    if p.exists():
        with open(p, encoding="utf-8") as f:
            e = json.load(f)
    else:
        e = {}
    e.setdefault("precos", {})
    e.setdefault("postados", {})
    e.setdefault("manuais_postados", [])
    e.setdefault("ultimo_resumo_cupons", "")
    return e


def salvar_estado(e):
    limite = (AGORA - timedelta(days=60)).strftime("%Y-%m-%d")
    for k in list(e["precos"]):
        e["precos"][k] = [x for x in e["precos"][k] if x[0] >= limite][-60:]
        if not e["precos"][k]:
            del e["precos"][k]
    for k in list(e["postados"]):
        if e["postados"][k]["data"] < limite:
            del e["postados"][k]
    with open(PASTA / "estado.json", "w", encoding="utf-8") as f:
        json.dump(e, f, ensure_ascii=False, indent=1, sort_keys=True)


# ---------------------------------------------------------------- oferta
def oferta(loja, id_, titulo, preco, link, preco_antigo=None, imagem=None,
           frete_gratis=False, nota=None, vendidos=None, oficial=False,
           categoria=None, cupom=None):
    return {
        "loja": loja, "id": f"{loja}:{id_}", "titulo": (titulo or "").strip(),
        "preco": preco, "preco_antigo": preco_antigo, "link": link,
        "imagem": imagem, "frete_gratis": frete_gratis, "nota": nota,
        "vendidos": vendidos, "oficial": oficial, "categoria": categoria,
        "cupom": cupom,
    }


# ---------------------------------------------------------------- Mercado Livre
def ml_link_afiliado(url):
    """Coloca seu código de afiliado (matt_word / matt_tool) no link."""
    word = os.getenv("ML_MATT_WORD", "").strip()
    tool = os.getenv("ML_MATT_TOOL", "").strip()
    url = url.split("#")[0]
    base, _, q = url.partition("?")
    if not word:
        return base
    params = {"matt_word": word}
    if tool:
        params["matt_tool"] = tool
    return base + "?" + urllib.parse.urlencode(params)


def ml_token():
    cid, sec = os.getenv("ML_CLIENT_ID"), os.getenv("ML_CLIENT_SECRET")
    if not (cid and sec):
        log("ML: falta ML_CLIENT_ID / ML_CLIENT_SECRET (app do Mercado Livre) — pulando")
        return None
    try:
        r = SESSAO.post("https://api.mercadolibre.com/oauth/token", data={
            "grant_type": "client_credentials", "client_id": cid,
            "client_secret": sec}, timeout=20)
        if r.ok:
            return r.json().get("access_token")
        log("ML: token recusado", r.status_code, r.text[:200])
    except requests.RequestException as ex:
        log("ML: erro ao pegar token", ex)
    return None


def ml_get(caminho, token, params=None, tentativas=3):
    for t in range(tentativas):
        r = SESSAO.get("https://api.mercadolibre.com" + caminho, params=params,
                       headers={"Authorization": f"Bearer {token}"}, timeout=25)
        if r.status_code == 429:
            time.sleep(5 * (t + 1))
            continue
        if not r.ok:
            raise RuntimeError(f"{caminho} -> {r.status_code} {r.text[:120]}")
        return r.json()
    raise RuntimeError(f"{caminho} -> 429 (limite de pedidos)")


def ml_imagem(prod):
    pics = prod.get("pictures") or []
    url = (pics[0].get("url") or pics[0].get("secure_url")) if pics else None
    return url.replace("http://", "https://") if url else None


def ml_preco_produto(pid, token):
    """Melhor anúncio (buy box) de um produto do catálogo."""
    prod = ml_get(f"/products/{pid}", token)
    bb = prod.get("buy_box_winner") or {}
    if not bb.get("price"):
        try:
            itens = ml_get(f"/products/{pid}/items", token, {"limit": 10}).get("results") or []
            itens = [i for i in itens if i.get("price")]
            if itens:
                bb = min(itens, key=lambda i: i["price"])
        except Exception:
            pass
    return prod, bb


def ml_busca_api(termo, token, max_produtos):
    res = ml_get("/products/search", token,
                 {"status": "active", "site_id": "MLB", "q": termo, "limit": max_produtos})
    saida = []
    for p in (res.get("results") or [])[:max_produtos]:
        pid = p.get("id")
        if not pid:
            continue
        try:
            prod, bb = ml_preco_produto(pid, token)
        except Exception as ex:
            log(f"ML: produto {pid} falhou:", str(ex)[:100])
            continue
        if not bb.get("price"):
            continue
        frete = (bb.get("shipping") or {}).get("free_shipping", False)
        saida.append(oferta(
            "ml", pid, prod.get("name") or p.get("name"), bb.get("price"),
            ml_link_afiliado(f"https://www.mercadolivre.com.br/p/{pid}"),
            preco_antigo=bb.get("original_price"), imagem=ml_imagem(prod) or ml_imagem(p),
            frete_gratis=frete, oficial=bool(bb.get("official_store_id"))))
        time.sleep(0.4)
    return saida


def fonte_mercadolivre(cats, cfg):
    token = ml_token()
    if not token:
        return []
    # rodízio: a cada hora pesquisa uma parte dos termos (não estoura o limite da API)
    termos = [(c, t) for c in cats for t in c["buscas"]]
    partes = max(1, int(cfg.get("ml_rodizio_partes", 4)))
    fatia = [x for i, x in enumerate(termos) if i % partes == AGORA.hour % partes]
    log(f"ML: API oficial — {len(fatia)} de {len(termos)} buscas nesta rodada")
    tudo = []
    for cat, termo in fatia:
        try:
            itens = ml_busca_api(termo, token, int(cfg.get("ml_produtos_por_busca", 8)))
        except Exception as ex:
            log(f"ML: falhou '{termo}':", str(ex)[:150])
            itens = []
        for o in itens:
            o["categoria"] = cat["nome"]
        tudo += itens
    return tudo


# ---------------------------------------------------------------- Shopee (API oficial de afiliados)
_shopee_esperas = [3, 6, 10, 15, 20]  # segundos; no total, até 5 novas tentativas por rodada


def _shopee_post(app_id, secret, query):
    """Chama a Shopee e, se ela responder "System Error" (10000, instabilidade), espera e tenta de novo."""
    while True:
        dados, resp = _shopee_chamar(app_id, secret, query)
        erro = (dados.get("errors") or [{}])[0]
        codigo = (erro.get("extensions") or {}).get("code")
        instavel = str(codigo) == "10000" or "system error" in str(erro.get("message") or "").lower()
        if not instavel or not _shopee_esperas:
            return dados, resp
        espera = _shopee_esperas.pop(0)
        log(f"Shopee: instável (System Error) — nova tentativa em {espera}s")
        time.sleep(espera)


def _shopee_chamar(app_id, secret, query):
    """Chama a Open API de afiliados da Shopee (assinatura SHA256 AppId+Timestamp+Payload+Secret)."""
    corpo = json.dumps({"query": query}, separators=(",", ":"))
    ts = str(int(time.time()))
    assinatura = hashlib.sha256((app_id + ts + corpo + secret).encode()).hexdigest()
    r = SESSAO.post("https://open-api.affiliate.shopee.com.br/graphql", data=corpo, timeout=25, headers={
        "Content-Type": "application/json",
        "Authorization": f"SHA256 Credential={app_id}, Timestamp={ts}, Signature={assinatura}"})
    try:
        return r.json(), r
    except ValueError:
        return {"errors": [{"message": f"HTTP {r.status_code}: {r.text[:200]}"}]}, r


SHOPEE_CAMPOS = [
    "itemId productName priceMin priceMax priceDiscountRate imageUrl offerLink sales ratingStar shopName shopType",
    "itemId productName priceMin priceDiscountRate imageUrl offerLink sales ratingStar",
    "itemId productName priceMin imageUrl offerLink",
]


def fonte_shopee(cats):
    app_id = (os.getenv("SHOPEE_APP_ID") or "").strip()
    secret = (os.getenv("SHOPEE_SECRET") or "").strip()
    if not (app_id and secret):
        log("Shopee: sem App ID/Secret ainda — pulando")
        return []
    # A Shopee não aceita "variables" do GraphQL: os valores vão escritos dentro da query.
    campos, falhas_seguidas, tudo = None, 0, []
    for cat in cats:
        for termo in cat["buscas"]:
            nodes = None
            for c in ([campos] if campos else SHOPEE_CAMPOS):
                q = ('{productOfferV2(keyword:%s,sortType:2,page:1,limit:20){nodes{%s}}}'
                     % (json.dumps(termo, ensure_ascii=False), c))
                try:
                    dados, resp = _shopee_post(app_id, secret, q)
                except Exception as ex:
                    log(f"Shopee: falhou '{termo}':", ex)
                    break
                if dados.get("errors"):
                    e = dados["errors"][0]
                    log("Shopee: erro", e.get("message"), json.dumps(e.get("extensions") or {})[:200],
                        "| HTTP", resp.status_code, "| campos:", c[:40])
                    continue
                nodes = ((dados.get("data") or {}).get("productOfferV2") or {}).get("nodes") or []
                campos = c
                break
            if nodes is None:
                falhas_seguidas += 1
                if falhas_seguidas >= 3:
                    log("Shopee: 3 buscas seguidas com erro — parando a Shopee nesta rodada")
                    return tudo
                continue
            falhas_seguidas = 0
            for n in nodes:
                tn = sem_acento(n.get("productName") or "")
                if not SHOPEE_TEMA.search(tn) or SHOPEE_FORA.search(tn):
                    continue  # a busca da Shopee devolve coisa fora do tema (ex.: bico de lava-jato)
                preco = _preco_feed(n.get("priceMin"))  # vem como "79.9" (ponto decimal)
                taxa = n.get("priceDiscountRate") or 0
                antigo = round(preco / (1 - taxa / 100), 2) if preco and 0 < taxa < 95 else None
                tudo.append(oferta(
                    "shopee", n["itemId"], n.get("productName"), preco, n.get("offerLink"),
                    preco_antigo=antigo, imagem=n.get("imageUrl"),
                    nota=nota_num(n.get("ratingStar")), vendidos=n.get("sales"),
                    oficial=1 in (n.get("shopType") or []),  # 1 = Shopee Mall
                    categoria=cat["nome"]))
            time.sleep(1)
    log(f"Shopee: {len(tudo)} produtos encontrados")
    return tudo


# ---------------------------------------------------------------- Shopee: Feed de produto (sem Open API)
SHOPEE_TEMA = re.compile(
    r"filamento.*(3d|pla|petg|abs|tpu|asa|1[.,]75|silk)|(pla|petg|abs|tpu)\b.*filamento"
    r"|impressora 3d|impressao 3d|3d printer|bambu ?lab|creality|anycubic|elegoo|flashforge|kingroon|sunlu|esun|voolt3d"
    r"|resina.*(3d|uv|lavavel|impressora|405)|hotend|nozzle.*(3d|impressora|printer|mk8|e3d|v6|bambu|ender|0[.,][2468] ?mm)|bico.*impressora 3d|(placa|mesa|chapa) pei"
    r"|aerografo|airbrush|posca|tinta.*(miniatura|modelismo|citadel|vallejo|plastimodel)"
    r"|pincel.*(miniatura|detalhe|kolinsky|modelismo)|pinceis.*(miniatura|detalhe|kolinsky|modelismo)"
    r"|secador.*filamento|dry ?box|micro ?retifica|alicate.*corte rente|lixa.*(modelismo|miniatura)")


SHOPEE_FORA = re.compile(
    r"nail|unha|maquiagem|cilios|sobrancelha|tatuagem|bolo|confeit|lampada|automotiv|farol|pingo"
    r"|porta frios|guardanapo|perfil estrutural|caneta 3d|infantil"
    r"|injector|injetor|gol |santana|parati|linha de pesca|pesca|jesus|rack|painel para tv|tv ate"
    r"|casa de boneca|decorativo|decoracao|make me|barbearia|cabelo"
    r"|car wash|car washer|lava ?jato|lavadora de alta|alta pressao|high pressure|pulverizador|jardim|irrigacao|mangueira|carro\b|car\b")


def _preco_feed(v):
    try:
        return float(str(v).strip()) if str(v).strip() else None
    except ValueError:
        return None


def shopee_link_afiliado(link, aff):
    if not link or not aff or "affiliate_id=" in link:
        return link
    return f"{link}{'&' if '?' in link else '?'}affiliate_id={aff}&sub_id=caverna3d"


def ler_feed_shopee(url, cats, aff):
    import csv, gzip, io, tempfile, zipfile
    csv.field_size_limit(10 ** 9)
    r = SESSAO.get(url, stream=True, timeout=180)
    r.raise_for_status()
    tmp = tempfile.TemporaryFile()
    for parte in r.iter_content(1 << 20):
        tmp.write(parte)
    tmp.seek(0)
    inicio = tmp.read(4)
    tmp.seek(0)
    if inicio[:2] == b"\x1f\x8b":
        bruto = gzip.GzipFile(fileobj=tmp)
    elif inicio[:2] == b"PK":
        z = zipfile.ZipFile(tmp)
        bruto = z.open(next(n for n in z.namelist() if n.lower().endswith(".csv")))
    else:
        bruto = tmp
    texto = io.TextIOWrapper(bruto, encoding="utf-8-sig", newline="")
    saida, lidos = [], 0
    for row in csv.DictReader(texto):
        lidos += 1
        titulo = row.get("title") or ""
        t = sem_acento(titulo)
        if not SHOPEE_TEMA.search(t) or SHOPEE_FORA.search(t):
            continue
        preco = _preco_feed(row.get("sale_price")) or _preco_feed(row.get("price"))
        antigo = _preco_feed(row.get("price"))
        if not preco:
            continue
        o = oferta("shopee", row.get("itemid"), titulo, preco,
                   shopee_link_afiliado(row.get("product_short link") or row.get("product_link"), aff),
                   preco_antigo=antigo if antigo and antigo > preco else None,
                   imagem=row.get("image_link") or None,
                   nota=nota_num(row.get("item_rating")),
                   oficial="shop_name" in row)
        ordem = sorted(cats, key=lambda c: c["nome"] == "Peças e upgrades")  # "bico" de aerógrafo não é peça
        cat = next((c for c in ordem if combina_categoria(o, c)), None)
        if not cat:
            continue
        o["categoria"] = cat["nome"]
        saida.append(o)
    log(f"Shopee feed: {lidos} produtos lidos, {len(saida)} do tema 3D")
    return saida


def fonte_shopee_feed(cats, cfg, estado):
    """Lê o Feed de produto da Shopee Afiliados (1x por dia) e guarda só os itens do tema."""
    urls = (os.getenv("SHOPEE_FEED_URLS") or "").split()
    if not urls:
        log("Shopee feed: sem SHOPEE_FEED_URLS ainda — pulando")
        return []
    cache = estado.get("shopee_feed") or {}
    if cache.get("data") != HOJE:
        aff = str(cfg.get("shopee_affiliate_id") or "")
        itens = {}
        for url in urls:
            try:
                for o in ler_feed_shopee(url, cats, aff):
                    itens[o["id"]] = o
            except Exception as ex:
                log("Shopee feed: falhou ao baixar um feed:", ex)
        if itens:
            melhores = sorted(itens.values(), key=lambda o: -((o["preco_antigo"] or o["preco"]) - o["preco"]) / (o["preco_antigo"] or o["preco"]))
            cache = {"data": HOJE, "itens": melhores[:200]}
            estado["shopee_feed"] = cache
    return [dict(o) for o in cache.get("itens", [])
            if SHOPEE_TEMA.search(sem_acento(o.get("titulo") or ""))
            and not SHOPEE_FORA.search(sem_acento(o.get("titulo") or ""))]


# ---------------------------------------------------------------- AliExpress (API de afiliados)
def _ali_assinar(params, secret):
    base = secret + "".join(f"{k}{params[k]}" for k in sorted(params)) + secret
    return hashlib.md5(base.encode("utf-8")).hexdigest().upper()


def fonte_aliexpress(cats, cfg):
    app_key = (os.getenv("ALIEXPRESS_APP_KEY") or "").strip()
    secret = (os.getenv("ALIEXPRESS_APP_SECRET") or "").strip()
    tracking = (os.getenv("ALIEXPRESS_TRACKING_ID") or str(cfg.get("aliexpress_tracking_id") or "")).strip()
    if not (app_key and secret and tracking):
        log("AliExpress: sem App Key / Secret / Tracking ID ainda — pulando")
        return []
    ali = cfg.get("aliexpress") or {}
    buscas = ali.get("buscas") or []
    preco_max = ali.get("preco_max", 400)
    tudo, falhas = [], 0
    for termo in buscas:
        params = {
            "app_key": app_key, "method": "aliexpress.affiliate.product.query",
            "timestamp": (datetime.utcnow() + timedelta(hours=8)).strftime("%Y-%m-%d %H:%M:%S"),
            "sign_method": "md5", "format": "json", "v": "2.0",
            "keywords": termo, "page_no": "1", "page_size": "20",
            "sort": "LAST_VOLUME_DESC", "target_currency": "BRL", "target_language": "PT",
            "ship_to_country": "BR", "tracking_id": tracking,
        }
        params["sign"] = _ali_assinar(params, secret)
        try:
            r = SESSAO.post("https://api-sg.aliexpress.com/sync", data=params, timeout=25)
            dados = r.json()
        except Exception as ex:
            log(f"AliExpress: falhou '{termo}':", ex)
            falhas += 1
            if falhas >= 3:
                break
            continue
        if "error_response" in dados:
            e = dados["error_response"]
            log("AliExpress: erro", e.get("code"), e.get("msg"), e.get("sub_msg") or "")
            falhas += 1
            if falhas >= 3:
                log("AliExpress: 3 erros seguidos — parando nesta rodada")
                break
            continue
        res = ((dados.get("aliexpress_affiliate_product_query_response") or {}).get("resp_result") or {})
        if str(res.get("resp_code")) not in ("200", "None"):
            log("AliExpress: resposta", res.get("resp_code"), res.get("resp_msg"))
            continue
        prods = (((res.get("result") or {}).get("products") or {}).get("product")) or []
        for p in prods:
            preco = _preco_feed(p.get("target_sale_price") or p.get("sale_price"))
            antigo = _preco_feed(p.get("target_original_price") or p.get("original_price"))
            if not preco or preco > preco_max or not p.get("promotion_link"):
                continue
            nota = None
            ev = str(p.get("evaluate_rate") or "").replace("%", "")
            try:
                nota = round(float(ev) / 20, 1) if ev else None   # 96% -> 4.8
            except ValueError:
                pass
            o = oferta("aliexpress", p.get("product_id"), p.get("product_title"), preco,
                       p.get("promotion_link"), preco_antigo=antigo if antigo and antigo > preco else None,
                       imagem=p.get("product_main_image_url"), nota=nota,
                       vendidos=p.get("lastest_volume"))
            cat = next((c for c in cats if combina_categoria(o, c)), None)
            if not cat:
                continue
            o["categoria"] = cat["nome"]
            tudo.append(o)
        falhas = 0
        time.sleep(1)
    log(f"AliExpress: {len(tudo)} produtos do tema encontrados")
    return tudo


# ---------------------------------------------------------------- ofertas manuais (Amazon, TikTok Shop, qualquer link)
def fonte_manual(estado):
    lista = carregar_yaml("ofertas_manuais.yaml", {}).get("ofertas") or []
    saida = []
    for i, m in enumerate(lista):
        if not m or not m.get("link") or not m.get("preco"):
            continue
        chave = hashlib.md5(f"{m['link']}|{m['preco']}".encode()).hexdigest()[:12]
        if chave in estado["manuais_postados"]:
            continue
        if m.get("postar_a_partir") and str(m["postar_a_partir"]) > AGORA.strftime("%Y-%m-%d %H:%M"):
            continue
        o = oferta(m.get("loja", "loja"), chave, m.get("titulo", "Oferta"),
                   float(m["preco"]), m["link"],
                   preco_antigo=float(m["preco_antigo"]) if m.get("preco_antigo") else None,
                   imagem=m.get("imagem"), frete_gratis=bool(m.get("frete_gratis")),
                   cupom=m.get("cupom"), categoria=m.get("categoria"))
        o["manual"] = True
        o["chave_manual"] = chave
        saida.append(o)
    return saida


# ---------------------------------------------------------------- filtro e pontuação
def combina_categoria(o, cat):
    t = sem_acento(o["titulo"])
    if cat.get("precisa") and not any(sem_acento(p) in t for p in cat["precisa"]):
        return False
    if any(sem_acento(p) in t for p in cat.get("evitar", [])):
        return False
    if cat.get("preco_max") and o["preco"] and o["preco"] > cat["preco_max"]:
        return False
    return True


def _kg_do_titulo(t):
    """Quantos kg o anúncio tem (1 kg se não disser). Entende 500g, 1kg, kit 3, 2 rolos..."""
    kg = None
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*kg\b", t)
    if m:
        kg = float(m.group(1).replace(",", "."))
    else:
        m = re.search(r"\b(\d{3,4})\s*g\b", t)
        if m:
            kg = int(m.group(1)) / 1000
    kg = kg or 1.0
    m = re.search(r"\b(?:kit|combo|pack|c/)\s*(?:com\s*)?(\d{1,2})\b|\b(\d{1,2})\s*(?:rolos|unidades|un\b|bobinas|carreteis|carretéis)", t)
    if m:
        n = int(m.group(1) or m.group(2))
        if 1 < n <= 20 and kg <= 1.0:
            kg *= n
    return kg


def melhores_check(o, m):
    """Filtro "só as melhores das melhores". Devolve (ok, motivo, pontos_extra)."""
    if not m or not m.get("ativo"):
        return True, "ok", 0
    t = sem_acento(o.get("titulo") or "").lower()
    preco = (o.get("cupom_calc") or {}).get("unitario") or o["preco"]
    # 0) Produto já impresso / pronto (boneco, enfeite...) não é oferta de insumo
    PRONTO = r"feit[oa]s? (em|na|com) (impressora|impressao|3d|resina)|impress[oa]s? em (3d|resina)|action figure|boneco|power rangers|estatua|busto|chaveiro|topo de bolo|enfeite"
    if re.search(PRONTO, t):
        return False, "produto impresso pronto", 0
    # Título fala em "impressão 3D" mas não é insumo/ferramenta de quem imprime (organizador, vaso, enfeite feitos em 3D)
    INSUMO = (r"filamento|resina|impressora|bico|nozzle|hotend|extrusor|\bpei\b|mesa (magnetica|aquecida)|placa|correia"
              r"|ventoinha|cooler|secador|dry ?box|\bcola\b|espatula|alicate|lixa|ferrament|removedor|ptfe|sensor|motor"
              r"|driver|termistor|heater|aquecedor|lavadora|estacao de cura|\bcura\b|tinta|pincel|aerografo|primer|posca"
              r"|retifica|estilete|pinca|rebarb|paquimetro|limpeza de bico|agulha")
    if re.search(r"impress(ao|o|a) (em )?3d|3d print|feito em 3d", t) and not re.search(INSUMO, t):
        return False, "produto impresso pronto", 0
    # 1) Impressoras: só abaixo do "bom preço" do modelo (compara com o preço normal real, não com o "De")
    PECA = r"bico|hotend|nozzle|placa|mesa|chapa|pei\b|extrusora|correia|ventoinha|cooler|peca|pecas|kit de|reposicao|filamento|resina|capa|suporte"
    eh_impressora = (o.get("categoria") or "").lower().startswith("impressora") or t.startswith("impressora")
    if eh_impressora and not re.search(PECA, t):
        for imp in m.get("impressoras") or []:
            if re.search(imp["regex"], t):
                if preco > imp["max"]:
                    return False, "impressora acima do bom preço", 0
                o["preco_antigo"] = imp["normal"] if imp["normal"] > preco else o["preco_antigo"]
                o["modelo_ref"] = imp["modelo"]
                o["_aprovado_melhores"] = True
                return True, "ok", (1 - preco / imp["normal"]) * 100 + 20
        return False, "impressora fora da lista conferida", 0
    # 2) Filamento e resina: teto de preço por kg
    if "filamento" in t or "resina" in t:
        # acessórios que só citam filamento/resina no título (carretel vazio, lâmpada UV, secadora...)
        NAO_MATERIAL = r"vazio|carretel|bobina vazia|suporte|secador|porta.?filamento|organizador|caixa|lampada|\bled\b|\buv\b|cura|lavadora|wash|sensor|extrusora|bico|hotend|caneta|tanque|\bvat\b|\bfep\b|filtro|miniatura|kit .*(pincel|tinta)|mangueira|fios? eletric"
        if re.search(NAO_MATERIAL, t):
            return False, "acessório, não é filamento/resina", 0
        for f in m.get("tetos_por_kg") or []:
            if re.search(f["regex"], t):
                kg = _kg_do_titulo(t)
                por_kg = preco / kg
                if por_kg < m.get("minimo_por_kg", 35):
                    return False, "preço por kg baixo demais (suspeito)", 0
                if por_kg > f["max"]:
                    return False, f"{f['nome']} acima de R$ {f['max']}/kg", 0
                o["preco_kg"] = round(por_kg, 2)
                o["_aprovado_melhores"] = True
                return True, "ok", (1 - por_kg / f["max"]) * 100 + 20
        return False, "filamento sem teto definido", 0
    # 3) Resto (ferramentas, peças, pintura): desconto alto e boa nota
    o["_desc_min_melhores"] = m.get("outros_desconto_minimo", 30)
    return True, "ok", 0


def avaliar(o, estado, filtros):
    """Devolve (pontos, motivo) ou (None, motivo) se não for boa oferta."""
    ok, motivo, extra = melhores_check(o, filtros.get("melhores"))
    if not ok:
        return None, motivo
    if o.get("loja") in (filtros.get("por_loja") or {}):
        filtros = {**filtros, **filtros["por_loja"][o["loja"]]}
    preco = o["preco"]
    if not preco or preco <= 0:
        return None, "sem preço"
    hist = [p for _, p in estado["precos"].get(o["id"], [])]
    desconto = 0.0
    if o["preco_antigo"] and o["preco_antigo"] > preco:
        desconto = (1 - preco / o["preco_antigo"]) * 100
    queda = 0.0
    if len(hist) >= 3:
        media = sum(hist) / len(hist)
        queda = (1 - preco / media) * 100
        if preco <= min(hist):
            queda += 3  # menor preço já visto
    o["desconto"] = round(desconto)
    o["queda"] = round(queda)
    o["menor_preco"] = bool(hist) and len(hist) >= 3 and preco <= min(hist)

    if desconto > 80:
        return None, "desconto suspeito"
    m = filtros.get("melhores") or {}
    nota_min = max(filtros["avaliacao_minima"], m.get("nota_minima", 0) if m.get("ativo") else 0)
    if o["nota"] is not None and o["nota"] < nota_min:
        return None, "nota baixa"
    if o.get("_desc_min_melhores") and desconto < o["_desc_min_melhores"] and queda < 15:
        return None, "desconto pequeno (melhores)"
    if o["vendidos"] is not None and o["vendidos"] < filtros["vendidos_minimo"]:
        return None, "poucas vendas"
    if not o.get("manual") and not o.get("_aprovado_melhores") and desconto < filtros["desconto_minimo"] and queda < filtros["queda_historica_minima"]:
        return None, "desconto pequeno"

    pontos = max(desconto, queda * 1.3)
    pontos += 5 if o["frete_gratis"] else 0
    pontos += 4 if o["oficial"] else 0
    pontos += min(6, math.log10((o["vendidos"] or 0) + 1) * 2)
    pontos += 3 if o["menor_preco"] else 0
    pontos += extra
    pontos += 50 if o.get("manual") else 0  # manuais têm prioridade
    return pontos, "ok"


def ja_postado(o, estado, dias):
    p = estado["postados"].get(o["id"])
    if not p:
        return False
    limite = (AGORA - timedelta(days=dias)).strftime("%Y-%m-%d")
    if p["data"] < limite:
        return False
    return o["preco"] > p["preco"] * 0.95  # só repete se caiu mais 5%


# ---------------------------------------------------------------- cupons
def cupons_validos():
    lista = carregar_yaml("cupons.yaml", {}).get("cupons") or []
    ok = []
    for c in lista:
        if c and not c.get("codigo") and c.get("codigos"):
            c["codigo"] = " / ".join(str(x) for x in c["codigos"])
        if not c or not c.get("codigo"):
            continue
        if c.get("validade") and str(c["validade"]) < HOJE:
            continue
        ok.append(c)
    return ok


def cupom_para(o, cupons):
    if o.get("cupom"):
        return {"codigo": o["cupom"], "descricao": ""}
    t = sem_acento(o["titulo"])
    for c in cupons:
        if c.get("loja") and sem_acento(c["loja"]) not in ("todas", o["loja"], sem_acento(NOMES_LOJA.get(o["loja"], ""))):
            continue
        palavras = c.get("palavras") or []
        if not palavras or any(sem_acento(p) in t for p in palavras):
            return c
    return None


def calc_cupom(o, c):
    """Cupom de % com compra mínima e limite (ex.: 8% acima de R$ 199, limite R$ 100).
    Calcula quantas unidades precisa levar e quanto sai cada uma. None se não der."""
    if not c or not c.get("percentual") or not o.get("preco"):
        return None
    p = float(o["preco"])
    pct = float(c["percentual"]) / 100
    minimo = float(c.get("minimo") or 0)
    limite = float(c.get("limite") or 1e9)
    n = max(1, math.ceil(minimo / p - 1e-9)) if minimo else 1
    t = sem_acento(o.get("titulo") or "")
    if n > 1 and not re.search(r"filamento|resina", t):
        return None           # só faz sentido levar várias unidades de insumo
    if n > int(c.get("max_unidades", 15)):
        return None
    total = n * p
    desc = min(total * pct, limite)
    return {"n": n, "total": round(total - desc, 2), "unitario": round((total - desc) / n, 2),
            "pct": c["percentual"], "minimo": minimo, "limite": c.get("limite"),
            "codigos": c.get("codigos") or [c["codigo"]]}


# ---------------------------------------------------------------- mensagens
NOMES_LOJA = {"ml": "Mercado Livre", "shopee": "Shopee", "amazon": "Amazon",
              "tiktok": "TikTok Shop", "aliexpress": "AliExpress"}


LOJA_BOLINHA = {"ml": "🟡", "shopee": "🟠", "amazon": "🔵", "tiktok": "⚫", "aliexpress": "🔴"}
CHAMADAS = ["🔥 OFERTA 🔥", "🛍️ OLHA SÓ ESSA OFERTA 🛍️", "🚨 PREÇO BAIXOU 🚨",
            "😱 ACHADO DO DIA 😱", "💥 CORRE QUE TÁ BARATO 💥"]


def wa_para_tg(t):
    """Converte a formatação do WhatsApp (*negrito*, _itálico_, ~riscado~) para HTML do Telegram."""
    t = html.escape(t, quote=False)
    t = re.sub(r"\*([^*\n]+)\*", r"<b>\1</b>", t)
    t = re.sub(r"(?<![\w/])_([^_\n]+)_(?![\w])", r"<i>\1</i>", t)
    t = re.sub(r"~([^~\n]+)~", r"<s>\1</s>", t)
    return t


def textos(o, cfg, cupom):
    """Monta a mensagem no estilo dos grupos de oferta (formato WhatsApp) e a versão Telegram."""
    loja = NOMES_LOJA.get(o["loja"], str(o["loja"]).title())
    bolinha = LOJA_BOLINHA.get(o["loja"], "🛒")
    titulo = o["titulo"][:110]
    if o.get("menor_preco"):
        chamada = "📉 MENOR PREÇO QUE JÁ VIMOS 📉"
    elif o.get("desconto", 0) >= 40:
        chamada = "💥 DESCONTÃO DE VERDADE 💥"
    else:
        chamada = random.choice(CHAMADAS)

    cc = o.get("cupom_calc")
    if cc:
        nome = re.sub(r"^.*?mais vendido:\s*", "", o["titulo"], flags=re.I)
        nome = re.sub(r"^(filamento|resina)\s+(para\s+impressora\s+)?(3d\s+)?", "", nome, flags=re.I)
        nome = re.sub(r"\b\d+([.,]\d+)?\s*(kg|g|mm)\b", " ", nome, flags=re.I)
        curto = " ".join(re.sub(r"[^\w\s,.-]", " ", nome).split()[:4]).upper()
        cada = " CADA" if cc["n"] > 1 else ""
        chamada = f"🔴🔥 *{curto} POR APENAS {reais(cc['unitario'])}{cada}!* 🤯🔥"
    wa = [chamada, "", f"🛒 *{titulo}*", ""]
    if o["preco_antigo"] and o["preco_antigo"] > o["preco"]:
        rotulo = "Preço normal" if o.get("modelo_ref") else "De"
        wa.append(f"❌ {rotulo} ~{reais(o['preco_antigo'])}~")
    linha = f"✅ Por *{reais(o['preco'])}*"
    if o.get("desconto", 0) >= 5:
        linha += f"  ({o['desconto']}% OFF)"
    wa.append(linha)
    if cc:
        wa += ["", "🎟️ " + ("Use um dos cupons para chegar nesse valor:" if len(cc["codigos"]) > 1
                           else "Use o cupom para chegar nesse valor:")]
        wa += [f"✅ *{x}*" for x in cc["codigos"]]
        regra = f"💰 {cc['pct']}% OFF"
        if cc["minimo"]:
            regra += f" acima de R$ {cc['minimo']:g}"
        if cc.get("limite"):
            regra += f", limite R$ {float(cc['limite']):g}"
        wa += ["", regra + "!"]
        if cc["n"] > 1:
            wa.append(f"📦 Leve {cc['n']} unidades por *{reais(cc['total'])}*!")
        wa.append("⏳ _Cupom pode esgotar a qualquer momento._")
        cupom = {k: v for k, v in (cupom or {}).items() if k == "link"} or None
    if cupom and cupom.get("codigo"):
        cod = str(cupom["codigo"])
        desc = cupom.get("descricao") or ""
        wa.append("")
        if " " in cod or "%" in cod or "R$" in cod:      # cupom de ativar (sem código)
            wa.append(f"🎟️ Cupom: *{cod}*" + (f" — {desc}" if desc else ""))
        else:
            wa.append(f"🎟️ Use o cupom *{cod}*" + (f" — {desc}" if desc else ""))
    if cupom and cupom.get("link"):
        wa.append(f"🎁 Resgate o cupom aqui: {cupom['link']}")
    extras = []
    if o["frete_gratis"]:
        extras.append("🚚 Frete grátis")
    if o["loja"] == "aliexpress":
        extras.append("📦 Envio internacional")
    if o.get("preco_kg") and abs(o["preco_kg"] - o["preco"]) > 0.5:
        extras.append(f"⚖️ {reais(o['preco_kg'])}/kg")
    if o["nota"]:
        extras.append(f"⭐ {o['nota']:.1f}")
    if extras:
        wa += ["", " | ".join(extras)]
    wa += ["", f"{bolinha} {loja}", f"👉 Compre aqui: {o['link']}", "",
           "⚠️ _Preço e estoque podem mudar a qualquer momento._"]
    grupo = cfg.get("link_grupo")
    if grupo:
        wa.append(f"📲 Grupo 👉 {grupo}")
    wa_txt = "\n".join(wa)
    return wa_para_tg(wa_txt), wa_txt


def mensagens_admin(cfg, estado, momento):
    """Mensagens de bastidor do admin (bom dia, caçando cupons, resumo do dia) em horários fixos."""
    feitas = estado.setdefault("msgs_admin", {})
    hoje_postadas = sum(1 for v in estado["postados"].values() if v.get("data") == HOJE)
    for m in cfg.get("mensagens_admin") or []:
        if m.get("quando", "antes") != momento or AGORA.hour != m.get("hora"):
            continue
        chave = f"{m['hora']}-{momento}"
        if feitas.get(chave) == HOJE:
            continue
        if "textos_dia_fraco" in m and hoje_postadas < m.get("minimo_dia_bom", 5):
            opcoes = m["textos_dia_fraco"]
        else:
            opcoes = m.get("textos") or []
        if not opcoes:
            continue
        txt = random.choice(opcoes).strip().format(n=hoje_postadas, link_grupo=cfg.get("link_grupo", ""))
        if TESTE:
            print("\n" + "-" * 60 + "\nADMIN: " + txt + "\n" + "-" * 60)
        else:
            try:
                enviar_telegram(wa_para_tg(txt), None, None)
                enfileirar_wa(txt)
            except Exception as ex:
                log("Erro na mensagem do admin:", ex)
                continue
        feitas[chave] = HOJE


def enviar_telegram(texto, imagem, botoes):
    token, chat = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        raise RuntimeError("Falta TELEGRAM_TOKEN ou TELEGRAM_CHAT_ID")
    base = f"https://api.telegram.org/bot{token}"
    markup = json.dumps({"inline_keyboard": botoes}) if botoes else None
    if imagem and len(texto) <= 1024:
        r = SESSAO.post(f"{base}/sendPhoto", data={
            "chat_id": chat, "photo": imagem, "caption": texto,
            "parse_mode": "HTML", "reply_markup": markup}, timeout=30)
        if r.ok:
            return
        log("Telegram: foto falhou, mandando só texto:", r.text[:150])
    r = SESSAO.post(f"{base}/sendMessage", data={
        "chat_id": chat, "text": texto, "parse_mode": "HTML",
        "disable_web_page_preview": "false", "reply_markup": markup}, timeout=30)
    if not r.ok:
        raise RuntimeError(f"Telegram recusou: {r.text[:200]}")


def botao_whatsapp(texto_wa):
    return "https://wa.me/?text=" + urllib.parse.quote(texto_wa)


def resumo_wa(o, cfg, cupom):
    """Versão curta da oferta para o pacote do WhatsApp."""
    cat = next((c for c in cfg["categorias"] if c["nome"] == o.get("categoria")), {})
    linhas = [f"{cat.get('emoji', '🔥')} *{o['titulo'][:80]}*"]
    preco = f"💰 *{reais(o['preco'])}*"
    if o["preco_antigo"] and o["preco_antigo"] > o["preco"]:
        preco = f"De ~{reais(o['preco_antigo'])}~ por *{reais(o['preco'])}*"
    linhas.append(preco)
    if o.get("cupom_calc"):
        cc = o["cupom_calc"]
        linhas.append(f"🎟️ Com cupom *{cc['codigos'][0]}*: {reais(cc['unitario'])}" + (" cada" if cc["n"] > 1 else ""))
    elif cupom:
        linhas.append(f"🎟️ Cupom: *{cupom['codigo']}*")
    linhas.append(f"👉 {o['link']}")
    return "\n".join(linhas)


def publicar_pacote(itens):
    """Uma mensagem no canal com botão que leva TODAS as ofertas da rodada
    para o WhatsApp de uma vez (dividido se ficar grande)."""
    if len(itens) < 2:
        return
    cab = f"🔥 *OFERTAS 3D — {AGORA:%d/%m %Hh}*\n"
    rod = "\n_#publi Preços podem mudar a qualquer momento._"
    pacotes, atual = [], []
    for t in itens:
        teste = cab + "\n\n".join(atual + [t]) + "\n" + rod
        if atual and len(botao_whatsapp(teste)) > 1900:
            pacotes.append(atual)
            atual = [t]
        else:
            atual.append(t)
    if atual:
        pacotes.append(atual)
    botoes = []
    for i, p in enumerate(pacotes, 1):
        txt = cab + "\n\n".join(p) + "\n" + rod
        nome = "📦 Mandar TODAS no WhatsApp" if len(pacotes) == 1 else f"📦 Mandar parte {i} de {len(pacotes)} no WhatsApp"
        botoes.append([{"text": nome, "url": botao_whatsapp(txt)}])
        if TESTE:
            print("\n" + "#" * 60 + f"\nPACOTE {i}:\n" + txt + "\n" + "#" * 60)
    if not TESTE:
        enviar_telegram(f"📦 <b>Pacote desta rodada:</b> {len(itens)} ofertas.\n"
                        "Toque no botão para mandar todas de uma vez no seu grupo do WhatsApp.",
                        None, botoes)


def enfileirar_wa(texto, imagem=None):
    """Guarda a mensagem em fila_whatsapp.json; a ponte no computador lê
    esse arquivo e manda sozinha no grupo do WhatsApp."""
    if TESTE:
        return
    p = PASTA / "fila_whatsapp.json"
    try:
        with open(p, encoding="utf-8") as f:
            fila = json.load(f)
    except Exception:
        fila = []
    if imagem and "mlstatic.com" in imagem:
        # WhatsApp só mostra a prévia (miniatura) com JPG; o Mercado Livre manda .webp
        imagem = re.sub(r"\.webp(\?.*)?$", ".jpg", imagem)
    fila.append({"id": f"{int(time.time() * 1000)}-{len(fila)}",
                 "texto": texto, "imagem": imagem or None})
    with open(p, "w", encoding="utf-8") as f:
        json.dump(fila[-250:], f, ensure_ascii=False, indent=1)  # guarda bastante: se o PC ficar offline, nada se perde


def destaque_wa(o, cupom, wa_cfg):
    """Só as melhores vão para o WhatsApp: com cupom, campeã de vendas,
    menor preço do histórico ou desconto alto. O Telegram recebe todas."""
    return (bool(cupom) or str(o.get("titulo", "")).startswith("🏆")
            or bool(o.get("menor_preco"))
            or (o.get("desconto") or 0) >= wa_cfg.get("desconto_minimo", 40))


def publicar(o, cfg, cupom, mandar_wa=True):
    tg, wa = textos(o, cfg, cupom)
    botoes = [[{"text": "🛒 Ver oferta", "url": o["link"]}],
              [{"text": "📲 Mandar no WhatsApp", "url": botao_whatsapp(wa)}]]
    if TESTE:
        print("\n" + "=" * 60 + "\n" + wa + "\n" + "=" * 60)
        return
    enviar_telegram(tg, o.get("imagem"), botoes)
    if mandar_wa:
        enfileirar_wa(wa, o.get("imagem"))


def resumo_cupons(cfg, cupons, estado):
    h = cfg.get("hora_resumo_cupons", -1)
    if h < 0 or AGORA.hour < h or estado["ultimo_resumo_cupons"] == HOJE or not cupons:
        return
    tg = [f"🎟️ <b>CUPONS DO DIA — {AGORA:%d/%m}</b>", ""]
    wa = [f"🎟️ *CUPONS DO DIA — {AGORA:%d/%m}*", ""]
    for c in cupons[:12]:
        loja = NOMES_LOJA.get(c.get("loja", ""), c.get("loja", "")).title() if c.get("loja") else ""
        val = f" (até {datetime.strptime(str(c['validade']), '%Y-%m-%d'):%d/%m})" if c.get("validade") else ""
        link = f"\n   {c['link']}" if c.get("link") else ""
        tg.append(f"• {html.escape(loja)}: <code>{html.escape(c['codigo'])}</code> — {html.escape(c.get('descricao',''))}{val}{link}")
        wa.append(f"• {loja}: *{c['codigo']}* — {c.get('descricao','')}{val}{link}")
    tg.append("\n<i>Confira as regras de cada cupom na loja.</i>")
    wa.append("\n_Confira as regras de cada cupom na loja._")
    if TESTE:
        print("\n" + "=" * 60 + "\n" + "\n".join(wa) + "\n" + "=" * 60)
    else:
        enviar_telegram("\n".join(tg), None,
                        [[{"text": "📲 Mandar no WhatsApp", "url": botao_whatsapp("\n".join(wa))}]])
        enfileirar_wa("\n".join(wa))
    estado["ultimo_resumo_cupons"] = HOJE


# ---------------------------------------------------------------- principal
def em_silencio(cfg):
    i, f = cfg.get("silencio_inicio", 23), cfg.get("silencio_fim", 7)
    h = AGORA.hour
    return (h >= i or h < f) if i > f else (i <= h < f)


def main():
    cfg = carregar_yaml("config.yaml", {})
    estado = carregar_estado()
    if em_silencio(cfg) and not TESTE:
        log("Horário de silêncio — não posto nada agora.")
        return

    fontes = cfg.get("fontes", {})
    cats = cfg["categorias"]
    candidatas = []
    if fontes.get("mercadolivre"):
        candidatas += fonte_mercadolivre(cats, cfg)
    if fontes.get("shopee"):
        candidatas += fonte_shopee(cats)
        candidatas += fonte_shopee_feed(cats, cfg, estado)
    if fontes.get("aliexpress"):
        candidatas += fonte_aliexpress(cats, cfg)
    log(f"{len(candidatas)} produtos encontrados nas lojas")

    # registra preço de hoje (1 por dia) para montar o histórico
    for o in candidatas:
        h = estado["precos"].setdefault(o["id"], [])
        if h and h[-1][0] == HOJE:
            h[-1][1] = min(h[-1][1], o["preco"]) if o["preco"] else h[-1][1]
        elif o["preco"]:
            h.append([HOJE, o["preco"]])

    if fontes.get("manual"):
        candidatas = fonte_manual(estado) + candidatas

    # sem repetição: mesmo id em várias buscas -> fica o primeiro
    vistos, unicas = set(), []
    for o in candidatas:
        if o["id"] not in vistos:
            vistos.add(o["id"])
            unicas.append(o)

    cupons = cupons_validos()
    for o in unicas:
        calc = calc_cupom(o, cupom_para(o, cupons))
        if calc and calc["unitario"] < o["preco"]:
            o["cupom_calc"] = calc
    boas = []
    motivos = {}
    for o in unicas:
        cat = next((c for c in cats if c["nome"] == o.get("categoria")), None)
        if cat and not o.get("manual") and not combina_categoria(o, cat):
            motivos["fora da categoria"] = motivos.get("fora da categoria", 0) + 1
            continue
        if ja_postado(o, estado, cfg.get("dias_sem_repetir", 4)):
            motivos["já postado"] = motivos.get("já postado", 0) + 1
            continue
        pts, motivo = avaliar(o, estado, {**cfg["filtros"], "melhores": cfg.get("melhores")})
        if pts is None:
            motivos[motivo] = motivos.get(motivo, 0) + 1
            continue
        boas.append((pts, o))
    log("Descartes:", motivos)

    boas.sort(key=lambda x: -x[0])
    # variedade: no máximo 1 por categoria por rodada
    escolhidas, cats_usadas = [], set()
    maximo = cfg.get("max_por_execucao", 3)
    dia = estado.setdefault("dia_postagens", {"data": HOJE, "n": 0})
    if dia.get("data") != HOJE:
        dia.update({"data": HOJE, "n": 0})
    limite_dia = (cfg.get("melhores") or {}).get("max_por_dia")
    if limite_dia:
        # espalha as ofertas pelo dia (7h às 23h) em vez de gastar tudo de manhã/tarde
        h_ini, h_fim = 7, 23
        frac = min(1.0, max(0.0, (AGORA.hour + AGORA.minute / 60 - h_ini + 0.5) / (h_fim - h_ini)))
        cota_ate_agora = max(1, math.ceil(limite_dia * frac))
        maximo = max(0, min(maximo, limite_dia - dia["n"], cota_ate_agora - dia["n"]))
        if not maximo:
            log(f"Limite do dia atingido ({limite_dia} ofertas) — nada a postar.")
    # vagas reservadas por loja (ex.: Shopee), para não ficar só Mercado Livre
    for loja, vagas in (cfg.get("vagas_por_loja") or {}).items():
        for pts, o in boas:
            if vagas <= 0 or len(escolhidas) >= maximo:
                break
            if o.get("loja") != loja or o in escolhidas or o.get("categoria") in cats_usadas:
                continue
            escolhidas.append(o)
            cats_usadas.add(o.get("categoria"))
            vagas -= 1
    for pts, o in boas:
        if len(escolhidas) >= maximo:
            break
        if o in escolhidas or (o.get("categoria") in cats_usadas and not o.get("manual")):
            continue
        escolhidas.append(o)
        cats_usadas.add(o.get("categoria"))
    log(f"{len(boas)} boas ofertas, postando {len(escolhidas)}")

    mensagens_admin(cfg, estado, "antes")
    pacote = []
    wa_cfg = cfg.get("whatsapp") or {}
    wa_dia = estado.setdefault("wa_dia", {"data": HOJE, "n": 0})
    if wa_dia.get("data") != HOJE:
        wa_dia.update({"data": HOJE, "n": 0})
    wa_vagas = max(0, min(wa_cfg.get("max_por_execucao", 1),
                          wa_cfg.get("max_por_dia", 20) - wa_dia["n"]))
    for o in escolhidas:
        try:
            cp = cupom_para(o, cupons)
            mandar_wa = wa_vagas > 0 and destaque_wa(o, cp, wa_cfg)
            publicar(o, cfg, cp, mandar_wa)
            if mandar_wa and not TESTE:
                wa_vagas -= 1
                wa_dia["n"] += 1
                log("Também vai para o WhatsApp:", o["titulo"][:60])
            pacote.append(resumo_wa(o, cfg, cp))
            estado["postados"][o["id"]] = {"data": HOJE, "preco": o["preco"]}
            dia["n"] += 1
            if o.get("manual"):
                estado["manuais_postados"].append(o["chave_manual"])
            log("Postado:", o["titulo"][:60], reais(o["preco"]))
            time.sleep(4)
        except Exception as ex:
            log("Erro ao postar:", ex)

    try:
        publicar_pacote(pacote)
    except Exception as ex:
        log("Erro no pacote do WhatsApp:", ex)

    try:
        resumo_cupons(cfg, cupons, estado)
    except Exception as ex:
        log("Erro no resumo de cupons:", ex)

    mensagens_admin(cfg, estado, "depois")

    if not TESTE:
        salvar_estado(estado)


if __name__ == "__main__":
    main()
