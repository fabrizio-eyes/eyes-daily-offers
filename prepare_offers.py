#!/usr/bin/env python3
"""Select real, in-stock discounted products from an Awin product feed."""

from __future__ import annotations

import csv
import gzip
import io
import html
import json
import os
import re
import urllib.request
from datetime import datetime, timezone
from pathlib import Path


# Keep only established sneaker, streetwear and premium casualwear labels.
BRAND_ALIASES = {
    "adidas": "adidas", "adidas originals": "adidas",
    "air jordan": "Jordan", "jordan": "Jordan", "jordan brand": "Jordan",
    "nike": "Nike", "new balance": "New Balance", "asics": "ASICS",
    "salomon": "Salomon", "on": "On", "on running": "On",
    "hoka": "HOKA", "hoka one one": "HOKA", "puma": "Puma",
    "converse": "Converse", "vans": "Vans",
    "timberland": "Timberland", "birkenstock": "Birkenstock",
    "dr. martens": "Dr. Martens", "dr martens": "Dr. Martens",
    "the north face": "The North Face", "tnf": "The North Face",
    "patagonia": "Patagonia", "arc'teryx": "Arc'teryx", "arcteryx": "Arc'teryx",
    "carhartt wip": "Carhartt WIP", "stone island": "Stone Island",
    "lacoste": "Lacoste", "polo ralph lauren": "Polo Ralph Lauren",
    "ralph lauren": "Polo Ralph Lauren",
    "autry": "Autry", "autry action shoes": "Autry", "saucony": "Saucony",
    "ugg": "UGG", "new era": "New Era", "mitchell & ness": "Mitchell & Ness",
    "a bathing ape": "BAPE", "bape": "BAPE", "stüssy": "Stüssy", "stussy": "Stüssy",
    "patta": "Patta", "ami paris": "AMI Paris", "a.p.c.": "A.P.C.", "apc": "A.P.C.",
    "c.p. company": "C.P. Company", "cp company": "C.P. Company",
    "fear of god essentials": "Fear of God Essentials", "represent": "Represent",
    "norwegian projects": "Norse Projects", "norse projects": "Norse Projects",
    "our legacy": "Our Legacy", "acne studios": "Acne Studios",
    "comme des garçons play": "Comme des Garçons Play", "comme des garcons play": "Comme des Garçons Play",
}


def curated_brand(value: str | None) -> str | None:
    normalized = " ".join((value or "").casefold().replace("®", "").replace("™", "").split())
    return BRAND_ALIASES.get(normalized)


def money(value: str | None) -> float | None:
    if not value:
        return None
    text = re.sub(r"[^0-9,.-]", "", value.strip().replace("\u00a0", ""))
    if not text or not re.search(r"\d", text):
        return None
    if "," in text and "." in text:
        decimal = "," if text.rfind(",") > text.rfind(".") else "."
        thousands = "." if decimal == "," else ","
        text = text.replace(thousands, "").replace(decimal, ".")
    elif "," in text:
        text = text.replace(".", "").replace(",", ".")
    try:
        amount = float(text)
    except ValueError:
        return None
    return amount if amount > 0 else None


def truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in {"1", "true", "yes", "y", "in stock", "available"}


def stock_quantity(value: str | None) -> float | None:
    if not value or not value.strip():
        return None
    normalized = re.sub(r"[^0-9,.-]", "", value.strip())
    try:
        return float(normalized.replace(",", "."))
    except ValueError:
        return None


def clean_title(value: str, merchant: str) -> str:
    title = " ".join(value.split())
    if merchant:
        title = re.sub(rf"\s*[|·]\s*{re.escape(merchant)}\s*$", "", title, flags=re.I)
    title = re.sub(r"\s*[|·]\s*(?:colou?r|farbe|taglia|size|größe|taille)\s*[:=].*$", "", title, flags=re.I)
    title = re.sub(r"\b(uomo|uomini|donna|donne|men|mens|women|womens|woman|men's|women's|herren|damen)\b", "", title, flags=re.I)
    colors = (
        "black", "white", "grey", "gray", "beige", "brown", "blue", "navy", "green", "red", "pink", "purple", "yellow", "orange", "cream", "cram", "ivory", "ecru", "tan", "khaki", "olive", "silver", "gold", "multicolor", "multi-colour", "color", "colour",
        "nero", "bianco", "bianca", "grigio", "grigia", "marrone", "blu", "verde", "rossa", "rosso", "rosa", "viola", "giallo", "gialla", "arancione", "crema", "avorio", "argento", "oro", "multicolore",
        "schwarz", "weiß", "weiss", "grau", "braun", "blau", "grün", "gruen", "rot", "gelb", "creme", "silber", "gold",
        "noir", "blanc", "blanche", "gris", "bleu", "vert", "rouge", "jaune", "crème", "argent", "doré",
    )
    color_pattern = r"\b(?:" + "|".join(re.escape(color) for color in sorted(set(colors), key=len, reverse=True)) + r")\b"
    title = re.sub(color_pattern, " ", title, flags=re.I)
    words = title.split()
    deduped: list[str] = []
    for word in words:
        if not deduped or word.casefold() != deduped[-1].casefold():
            deduped.append(word)
    return re.sub(r"\s+", " ", " ".join(deduped)).strip(" -|·,")


def extract_coupon_code(value: str) -> str | None:
    match = re.search(r"\b(?:codice|coupon|voucher|code)\s*[:=]?\s*([A-Z0-9][A-Z0-9-]{2,})\b", value, re.I)
    return match.group(1).upper() if match else None


def load_feed(url: str) -> io.TextIOBase:
    request = urllib.request.Request(url, headers={"User-Agent": "Eyes-Awin-Offers/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=240) as response:
            payload = response.read()
    except Exception:
        # Do not let HTTP exceptions print the secret URL in Actions logs.
        raise SystemExit("Non riesco a scaricare il feed Awin; il link è stato nascosto dai log.") from None
    raw = gzip.decompress(payload) if payload[:2] == b"\x1f\x8b" else payload
    return io.TextIOWrapper(io.BytesIO(raw), encoding="utf-8-sig", errors="replace", newline="")


def first_price(row: dict[str, str], *fields: str) -> float | None:
    for field in fields:
        price = money(row.get(field))
        if price is not None:
            return price
    return None


def main() -> None:
    url = os.environ.get("AWIN_FEED_URL", "").strip()
    if not url:
        raise SystemExit("Manca il segreto AWIN_FEED_URL.")

    stream = load_feed(url)
    sample = stream.read(8192)
    stream.seek(0)
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel

    candidates: list[dict] = []
    for row in csv.DictReader(stream, dialect=dialect):
        if not row:
            continue
        if "in_stock" in row and not truthy(row.get("in_stock")):
            continue
        if "is_for_sale" in row and not truthy(row.get("is_for_sale")):
            continue
        quantity = stock_quantity(row.get("stock_quantity"))
        if quantity is not None and quantity < 1:
            continue

        sale = first_price(row, "search_price", "display_price", "store_price")
        retail = first_price(row, "rrp_price", "base_price_amount", "product_price_old")
        if sale is None or retail is None or retail <= sale:
            continue
        if (row.get("currency") or "EUR").strip().upper() != "EUR":
            continue
        image_url = row.get("merchant_image_url") or row.get("large_image") or row.get("aw_image_url") or ""
        affiliate_url = row.get("aw_deep_link") or ""
        if not image_url or not affiliate_url:
            continue

        merchant = " ".join((row.get("merchant_name") or "").split())
        brand = curated_brand(row.get("brand_name"))
        if not brand:
            continue
        audience_text = " ".join((row.get(field) or "") for field in ("product_name", "merchant_category", "category_name", "product_type"))
        if re.search(r"\b(women'?s?|womens|woman|ladies|girls?|female|donna|donne|damen|dames|femme)\b", audience_text, flags=re.I):
            continue
        name = clean_title(row.get("product_name") or "", merchant)
        if re.search(r"\b(juniors?|kids?|youth|children|child|baby|babies|infant|toddler|newborn|neonat[oaie]|bambin[oaie]|ragazz[oaie])\b", name, flags=re.I):
            continue
        opening = " ".join(name.split()[:4])
        if name and not re.search(rf"\b{re.escape(brand)}\b", opening, flags=re.I):
            name = f"{brand} {name}"
        if not name or not merchant:
            continue

        percent = round((retail - sale) / retail * 100)
        candidates.append({
            "title": name,
            "brand": brand,
            "merchant": merchant,
            "retail_price": round(retail, 2),
            "sale_price": round(sale, 2),
            "discount_percent": percent,
            "discount_amount": round(retail - sale, 2),
            "image": image_url,
            "affiliate_url": affiliate_url,
            "product_url": row.get("merchant_deep_link") or "",
            "currency": row.get("currency") or "EUR",
            "coupon_code": extract_coupon_code(row.get("promotional_text") or ""),
        })

    candidates.sort(key=lambda item: (item["discount_percent"], item["discount_amount"]), reverse=True)
    offers = []
    seen_titles: set[str] = set()
    seen_brands: set[str] = set()
    remaining: list[dict] = []
    for candidate in candidates:
        key = re.sub(r"\W+", " ", f'{candidate["merchant"]} {candidate["title"]}'.casefold()).strip()
        if key in seen_titles:
            continue
        seen_titles.add(key)
        if candidate["brand"].casefold() not in seen_brands:
            offers.append(candidate)
            seen_brands.add(candidate["brand"].casefold())
        else:
            remaining.append(candidate)
        if len(offers) == 5:
            break
    if len(offers) < 5:
        for candidate in remaining:
            offers.append(candidate)
            if len(offers) == 5:
                break
    if not offers:
        raise SystemExit("Il feed non contiene offerte con stock e sconto verificabili.")

    out = Path("site")
    out.mkdir(exist_ok=True)
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "count": len(offers),
        "offers": offers,
    }
    (out / "offers.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [f'{len(offers)} offerte streetwear Awin verificate', ""]
    for offer in offers:
        retail_text = f'{offer["retail_price"]:,.2f}'.replace(",", "X").replace(".", ",").replace("X", ".")
        sale_text = f'{offer["sale_price"]:,.2f}'.replace(",", "X").replace(".", ",").replace("X", ".")
        lines += [
            f'{offer["title"]} | {offer["merchant"]}',
            f'Retail: {retail_text} €',
            f'*Prezzo scontato: {sale_text} € (-{offer["discount_percent"]}%)*',
            f'*Codice: {offer["coupon_code"]}*' if offer["coupon_code"] else "",
            f'[Apri offerta]({offer["affiliate_url"]})',
            f'![Foto prodotto]({offer["image"]})',
            "",
        ]
    (out / "offers.txt").write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
    cards = []
    for offer in offers:
        image = html.escape(offer["image"], quote=True)
        title = html.escape(offer["title"])
        merchant = html.escape(offer["merchant"])
        link = html.escape(offer["affiliate_url"], quote=True)
        image_attr = html.escape(offer["image"], quote=True)
        title_attr = html.escape(offer["title"], quote=True)
        merchant_attr = html.escape(offer["merchant"], quote=True)
        link_attr = html.escape(offer["affiliate_url"], quote=True)
        code_attr = html.escape(offer["coupon_code"] or "", quote=True)
        coupon = f'<p><strong>Codice: {html.escape(offer["coupon_code"])}</strong></p>' if offer["coupon_code"] else ""
        cards.append(
            f'<article><img src="{image}" alt="Foto {title}"><div class="details"><h2>{title}</h2>'
            f'<p class="brand">{html.escape(offer["brand"])} · {merchant}</p>'
            f'<p>Retail: € {offer["retail_price"]:.2f}</p>'
            f'<p><strong>Prezzo scontato: € {offer["sale_price"]:.2f} (-{offer["discount_percent"]}%)</strong></p>'
            f'{coupon}<a class="offer-link" href="{link}" rel="nofollow sponsored">Apri offerta</a>'
            f'<div class="actions"><button class="copy-text" data-title="{title_attr}" '
            f'data-brand="{merchant_attr}" data-retail="{offer["retail_price"]:.2f}" '
            f'data-price="{offer["sale_price"]:.2f}" data-discount="{offer["discount_percent"]}" '
            f'data-code="{code_attr}" data-link="{link_attr}">Copia testo + link</button>'
            f'<button class="copy-image" data-image="{image_attr}">Copia immagine</button></div>'
            f'<p class="status" aria-live="polite"></p></div></article>'
        )
    page = """<!doctype html><html lang="it"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Offerte del giorno · Eyes</title><style>
body{font:16px system-ui,sans-serif;background:#f4f6f3;color:#17221d;margin:0;padding:24px}main{max-width:900px;margin:auto}h1{color:#14563e}article{display:flex;gap:18px;background:white;border:1px solid #dce5df;border-radius:16px;padding:16px;margin:14px 0}article>img{width:140px;height:140px;object-fit:contain;background:#f4f6f3;border-radius:12px}.details{flex:1;min-width:0}h2{font-size:20px;margin:0 0 6px}.brand{color:#53645b;font-size:14px}p{margin:6px 0}a{color:#14563e}.offer-link{display:inline-block;margin-top:8px}.actions{display:flex;gap:10px;margin-top:12px}.actions button{font:inherit;font-size:14px;border:1px solid #cbd9d0;border-radius:9px;padding:9px 13px;background:#fff;color:#14563e;cursor:pointer}.actions button:hover{background:#edf5ef}.status{font-size:13px;color:#53645b;min-height:1em}@media(max-width:540px){body{padding:14px}article{gap:12px;padding:12px}article>img{width:92px;height:92px}.actions{flex-wrap:wrap}.actions button{flex:1}}
</style><main><h1>5 offerte streetwear del giorno</h1><p>Solo marchi selezionati · prezzi e disponibilità dal feed Awin.</p>__CARDS__</main>
<script>
const euro=n=>new Intl.NumberFormat('it-IT',{style:'currency',currency:'EUR'}).format(Number(n));
document.querySelectorAll('.copy-text').forEach(button=>button.addEventListener('click',async()=>{
 const d=button.dataset, card=button.closest('article');
 const lines=[`${d.title} | ${d.brand}`,`Prezzo retail: ${euro(d.retail)}`,`*Prezzo scontato: ${euro(d.price)} (-${d.discount}%)*`,d.code?`*Codice: ${d.code}*`:null,d.link].filter(Boolean);
 try{await navigator.clipboard.writeText(lines.join('\\n'));card.querySelector('.status').textContent='Testo e link copiati.'}
 catch{card.querySelector('.status').textContent='Copia non riuscita: consenti gli appunti nel browser.'}
}));
document.querySelectorAll('.copy-image').forEach(button=>button.addEventListener('click',async()=>{
 const card=button.closest('article'), status=card.querySelector('.status');
 try{
  if(!navigator.clipboard?.write||!window.ClipboardItem)throw new Error('clipboard non supportata');
  const response=await fetch(button.dataset.image,{mode:'cors'}); if(!response.ok)throw new Error('immagine non disponibile');
  const bitmap=await createImageBitmap(await response.blob()), canvas=document.createElement('canvas');
  canvas.width=bitmap.width;canvas.height=bitmap.height;canvas.getContext('2d').drawImage(bitmap,0,0);
  const png=await new Promise(resolve=>canvas.toBlob(resolve,'image/png')); if(!png)throw new Error('conversione non riuscita');
  await navigator.clipboard.write([new ClipboardItem({'image/png':png})]);status.textContent='Immagine copiata.';
 }catch{
  status.textContent='Copia diretta non disponibile. Apri la foto per copiarla manualmente: ';
  const link=document.createElement('a');link.href=button.dataset.image;link.target='_blank';link.rel='noopener';link.textContent='Apri la foto';status.append(link);
 }
}));
</script></main></html>""".replace("__CARDS__", "\n".join(cards)).replace("5 offerte streetwear del giorno", f"{len(offers)} offerte streetwear del giorno")
    (out / "index.html").write_text(page, encoding="utf-8")


if __name__ == "__main__":
    main()
