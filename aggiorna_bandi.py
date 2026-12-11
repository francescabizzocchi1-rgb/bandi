import os
import re
import html as html_lib
import json
import time
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime
from google import genai
from pydantic import BaseModel

# ==========================================
# 1. PROFILO CALIBRATO SUL CV (JUNIOR - LM-6 + MASTER ONCOLOGIA)
# ==========================================
REGIONI_TARGET = [
    "Emilia-Romagna", "Lombardia", "Piemonte", "Veneto", "Toscana",
    "Lazio", "Campania", "Abruzzo", "Liguria", "Friuli-Venezia Giulia",
    "Trentino-Alto Adige", "Umbria", "Marche", "Valle d'Aosta"
]

PROFILO_CV = (
    "Francesca Bizzocchi - Biologa abilitata (Sez. A, 2026), Laurea Magistrale LM-6 in Scienze Biomolecolari, "
    "Genomiche e Cellulari (UniPR, 108/110) e Master Universitario di I livello in Patologia Molecolare Predittiva "
    "in Oncologia (UniTO, in corso fino a marzo 2027). Profilo JUNIOR / ENTRY-LEVEL. "
    "Competenze: NGS (Next-Generation Sequencing) su tumori solidi, estrazione acidi nucleici (DNA, RNA, miRNA), "
    "microdissezione, PCR, FISH, colture cellulari sterili hPSC (2D/3D) e differenziamento cardiomiociti, "
    "immunofluorescenza e microscopia confocale, sperimentazione in vivo, nanomateriali (SiC-NWs), "
    "preparazioni galeniche, analisi dati (ImageJ, MATLAB, GraphPad Prism 9), Inglese fluente."
)

# Fonti pubbliche: Gazzetta Ufficiale (Concorsi/Dottorati), CNR, EURAXESS, Pharma/Biotech
FEED_PUBBLICI = [
    ("Gazzetta Ufficiale - Concorsi & Dottorati", "https://www.gazzettaufficiale.it/rss/S4"),
    ("CNR - Bandi e Borse di Ricerca", "https://www.urp.cnr.it/rss/bandi.xml"),
    ("EURAXESS - Dottorati (PhD) Italia", "https://euraxess.ec.europa.eu/jobs/search/rss?f%5B0%5D=job_country%3A310&f%5B1%5D=research_profile%3AFirst%20Stage%20Researcher%20%28R1%29"),
    ("EURAXESS - Ricerca & Assegni Italia", "https://euraxess.ec.europa.eu/jobs/search/rss?f%5B0%5D=job_country%3A310"),
    ("Chiesi Farmaceutici - Careers", "https://jobs.chiesi.com/services/rss/job/"),
    ("Chiesi Farmaceutici - Sitemap", "https://jobs.chiesi.com/sitemap.xml"),
    ("Bandi Dottorato & Assegni Biologia", "https://www.careerjet.it/rss?s=dottorato+OR+assegno+ricerca+biologia&l=Italia"),
    ("Pharma & Biotech Junior (R&D / QC / NGS)", "https://www.careerjet.it/rss?s=biologo+farmaceutica+OR+molecular+biology+junior&l=Italia"),
]

# ==========================================
# 2. NORMALIZZAZIONE URL
# ==========================================
def normalizza_url(raw_url, base_url=""):
    if not raw_url:
        return None
    u = html_lib.unescape(raw_url).strip().strip("\"'<>().,;:")
    if not u or u.startswith(("javascript:", "mailto:", "#")):
        return None
    if u.startswith("//"):
        u = "https:" + u
    elif u.startswith("/") and base_url:
        u = urllib.parse.urljoin(base_url, u)
    elif u.startswith("www."):
        u = "https://" + u

    if not u.startswith(("http://", "https://")):
        return None

    parsed = urllib.parse.urlparse(u)
    if not parsed.netloc or "." not in parsed.netloc:
        return None
    return u

# ==========================================
# 3. RACCOLTA DATI DA FEED RSS E SITEMAP CARRIERE
# ==========================================
def scarica_fonti():
    voci = []
    link_visti = set()
    headers = {"User-Agent": "Mozilla/5.0"}

    for fonte, url in FEED_PUBBLICI:
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as resp:
                xml_data = resp.read()
            root = ET.fromstring(xml_data)

            # Caso 1: Standard RSS (<item>) — mantiene il link diretto ufficiale (inclusa Gazzetta Ufficiale)
            items = root.findall(".//item")
            if items:
                for item in items[:50]:
                    titolo = html_lib.unescape(item.findtext("title") or "").strip()
                    link_raw = (item.findtext("link") or "").strip()
                    desc_raw = item.findtext("description") or ""
                    desc_clean = " ".join(re.sub(r"<[^>]+>", " ", html_lib.unescape(desc_raw)).split())[:450]
                    pub_date = (item.findtext("pubDate") or "").strip()

                    link_finale = normalizza_url(link_raw, base_url=url)
                    if not link_finale or link_finale in link_visti:
                        continue

                    link_visti.add(link_finale)
                    voci.append({
                        "id": len(voci),
                        "fonte": fonte,
                        "titolo": titolo,
                        "descrizione": desc_clean,
                        "data_pubblicazione": pub_date,
                        "link": link_finale
                    })
                continue

            # Caso 2: Sitemap XML aziendale (es. Chiesi /url/loc)
            urls = root.findall(".//{http://www.sitemaps.org/schemas/sitemap/0.9}loc")
            for u in urls[:80]:
                loc = normalizza_url(u.text or "", base_url=url)
                if loc and "/job/" in loc and loc not in link_visti:
                    link_visti.add(loc)
                    slug = urllib.parse.unquote(loc.split("/job/")[-1]).replace("-", " ").replace("/", " ")
                    voci.append({
                        "id": len(voci),
                        "fonte": fonte,
                        "titolo": slug.strip(),
                        "descrizione": f"Posizione aperta pubblicata sul portale carriere {fonte}",
                        "data_pubblicazione": "",
                        "link": loc
                    })
        except Exception as e:
            print(f"Nota su {fonte}: {e}")

    return voci

# ==========================================
# 4. FILTRAGGIO CON GEMINI + PARACADUTE LOCALE
# ==========================================
class OpportunitaTrovata(BaseModel):
    id: int              # ID esatto dell'elemento in ingresso (garantisce link integro)
    categoria: str       # "Dottorato (PhD)", "Ricerca / Atenei" oppure "Pharma / Biotech"
    ente: str
    regione: str
    titolo: str
    motivo_breve: str
    scadenza: str

class ListaOpportunita(BaseModel):
    opportunita: list[OpportunitaTrovata]

def filtro_parole_chiave_riserva(voci_grezze):
    parole_include = [
        "biolog", "oncolog", "molecol", "genomic", "ricerc", "sanitar", "patolog",
        "biotecnolog", "laborator", "ngs", "cellul", "quality", "r&d", "clinical",
        "scientist", "graduate", "junior", "borsa", "assegno", "dottorat", "phd", "chiesi"
    ]
    parole_escludi = [
        "dirigente medico", "infermier", "ostetric", "fisioterap", "amministrativ",
        "ingegner", "contabil", "autista", "operaio", "manutent", "senior manager", "director"
    ]
    risultati = []
    for v in voci_grezze:
        testo = (v["titolo"] + " " + v["descrizione"]).lower()
        if any(p in testo for p in parole_include) and not any(e in testo for e in parole_escludi):
            if any(k in (v["fonte"] + " " + testo).lower() for k in ["dottorat", "phd", "doctoral", "first stage researcher"]):
                cat = "Dottorato (PhD)"
            elif any(k in (v["fonte"] + " " + testo).lower() for k in ["chiesi", "pharma", "farmaceut", "biotech", "quality", "r&d", "scientist", "clinical"]):
                cat = "Pharma / Biotech"
            else:
                cat = "Ricerca / Atenei"

            risultati.append({
                "categoria": cat,
                "ente": v["fonte"].split(" - ")[0],
                "regione": "Italia (Vedi bando)",
                "titolo": v["titolo"],
                "motivo_breve": "In linea con profilo Junior LM-6 / Oncologia Molecolare",
                "scadenza": "Aperta / Vedi link",
                "link": v["link"]
            })
    return risultati

def filtra_con_ai(client, voci_grezze):
    oggi = datetime.now().strftime("%d/%m/%Y")
    regioni_str = ", ".join(REGIONI_TARGET)

    if not voci_grezze:
        return []

    mappa_voci = {v["id"]: v for v in voci_grezze}
    voci_per_prompt = [
        {
            "id": v["id"],
            "fonte": v["fonte"],
            "titolo": v["titolo"],
            "descrizione": v["descrizione"]
        }
        for v in voci_grezze
    ]

    prompt = f"""
    Oggi è il {oggi}. Analizza questo elenco di bandi (inclusi quelli della Gazzetta Ufficiale) e offerte di lavoro, e seleziona SOLO quelli adatti al profilo junior della candidata.

    PROFILO CANDIDATA:
    {PROFILO_CV}

    REGIONI AMMESSE:
    {regioni_str} (includi Lazio, Campania e Abruzzo oltre alle regioni del Nord e Centro; includi anche bandi nazionali o senza città specificata se in Italia; escludi sedi esclusivamente in altre regioni non elencate).

    REGOLE DI SELEZIONE:
    1. PRIORITÀ MASSIMA:
       - Bandi di Dottorato (PhD / First Stage Researcher R1) in ambito biomedico, oncologico, biologia molecolare/cellulare, genomica, biotecnologie o nanomedicina.
       - Bandi di Atenei, IRCCS, CNR e Gazzetta Ufficiale per borse di ricerca, assegni di ricerca o ricercatore sanitario junior aperti a LM-6.
       - Posizioni Pharma/Biotech entry-level o junior (R&D Scientist Junior, Molecular Diagnostics, QC/QA Analyst, Clinical Research/CTA/CRA junior, Medical Affairs junior, Field Application Specialist, Graduate Program).
    2. ESCLUSIONI RIGIDE: Escludi posizioni Senior/Manager/Director, escludi concorsi per Dirigente Biologo che richiedono obbligatoriamente 4 anni di Scuola di Specializzazione (a meno che non basti la LM-6), ed escludi ruoli per Medici, Infermieri, Ingegneri o amministrativi.
    3. Restituisci il campo 'id' esatto dell'elemento scelto.
    4. CATEGORIA: Imposta 'categoria' esattamente su uno di questi tre valori:
       - "Dottorato (PhD)"
       - "Ricerca / Atenei"
       - "Pharma / Biotech"
    5. Deduci 'ente' (nome dell'Università, IRCCS, CNR, Gazzetta Ufficiale o Azienda Pharma) e 'regione' (es. "Emilia-Romagna", "Lazio", "Campania", "Abruzzo", "Piemonte", "Lombardia", o "Nazionale / Varie").
    6. Estrai 'scadenza' in formato YYYY-MM-DD se presente, altrimenti scrivi "Aperta / Vedi link".
    7. In 'motivo_breve' scrivi max 12 parole sul perché è adatto al suo CV (es. "Dottorato Oncologia Molecolare / NGS - LM-6").

    ELENCO OPPORTUNITÀ DA ANALIZZARE:
    {json.dumps(voci_per_prompt, ensure_ascii=False)}
    """

    for tentativo in range(1, 5):
        try:
            print(f"Tentativo AI {tentativo}/4 con gemini-3.5-flash-lite...")
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "response_schema": ListaOpportunita,
                    "temperature": 0.1,
                },
            )
            dati = json.loads(response.text)
            risultati = []
            for item in dati.get("opportunita", []):
                voce_orig = mappa_voci.get(item.get("id"))
                if voce_orig and voce_orig["link"].startswith(("http://", "https://")):
                    item["link"] = voce_orig["link"]
                    risultati.append(item)
            print("Filtraggio AI completato con successo!")
            return risultati
        except Exception as e:
            print(f"Server occupato al tentativo {tentativo}: {e}")
            if tentativo < 4:
                time.sleep(20)

    print("Server Google congestionati: applico filtro locale calibrato sul CV.")
    return filtro_parole_chiave_riserva(voci_grezze)

# ==========================================
# 5. GENERAZIONE PAGINA HTML
# ==========================================
def genera_html(lista_filtrata):
    ora_aggiornamento = datetime.now().strftime("%d/%m/%Y alle %H:%M")

    righe_html = ""
    contatore_valide = 0
    for item in lista_filtrata:
        link = item.get("link", "")
        if not link.startswith(("http://", "https://")):
            continue
        contatore_valide += 1

        cat = item.get("categoria", "Ricerca / Atenei")
        if "dottorato" in cat.lower() or "phd" in cat.lower():
            badge_class = "badge-phd"
            icona_cat = "🎓"
            data_cat = "phd"
        elif "pharma" in cat.lower():
            badge_class = "badge-pharma"
            icona_cat = "💊"
            data_cat = "pharma"
        else:
            badge_class = "badge-ricerca"
            icona_cat = "🔬"
            data_cat = "ricerca"

        righe_html += f"""
        <tr class="riga-bando" data-categoria="{data_cat}">
            <td>
                <span class="badge {badge_class}">{icona_cat} {cat}</span><br>
                <strong>{item['ente']}</strong><br>
                <span class="regione">{item['regione']}</span>
            </td>
            <td>
                <div class="titolo">{item['titolo']}</div>
                <div class="requisito">🧬 {item['motivo_breve']}</div>
            </td>
            <td class="scadenza">{item['scadenza']}</td>
            <td><a href="{link}" target="_blank" rel="noopener noreferrer" class="btn">Apri Bando ↗</a></td>
        </tr>
        """

    if not righe_html:
        righe_html = (
            '<tr><td colspan="4" style="text-align:center; padding: 30px; color: #64748b;">'
            'Nessun nuovo bando pubblicato nei flussi odierni. '
            'Consulta i portali ufficiali Pharma e Atenei qui sotto per le opportunità aperte!'
            '</td></tr>'
        )

    html = f"""<!DOCTYPE html>
<html lang="it">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Career, PhD & Bandi Monitor — Francesca Bizzocchi (LM-6)</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f1f5f9; color: #1e293b; margin: 0; padding: 20px; }}
        .container {{ max-width: 1180px; margin: 0 auto; background: white; padding: 28px; border-radius: 14px; box-shadow: 0 4px 12px rgba(0,0,0,0.08); }}
        h1 {{ margin-top: 0; color: #0f172a; font-size: 1.55rem; }}
        h2 {{ font-size: 1.15rem; color: #0f172a; margin-top: 32px; margin-bottom: 12px; border-left: 4px solid #2563eb; padding-left: 10px; }}
        .meta {{ color: #475569; font-size: 0.9rem; margin-bottom: 20px; padding-bottom: 15px; border-bottom: 1px solid #e2e8f0; line-height: 1.6; }}
        .filter-bar {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; align-items: center; }}
        .fbtn {{ background: #f8fafc; border: 1px solid #cbd5e1; color: #334155; padding: 6px 14px; border-radius: 99px; font-size: 0.84rem; font-weight: 600; cursor: pointer; transition: all 0.15s; }}
        .fbtn:hover, .fbtn.active {{ background: #0f172a; color: white; border-color: #0f172a; }}
        table {{ width: 100%; border-collapse: collapse; margin-top: 6px; }}
        th {{ background: #f8fafc; text-align: left; padding: 12px; font-size: 0.82rem; text-transform: uppercase; color: #475569; border-bottom: 2px solid #e2e8f0; }}
        td {{ padding: 14px 12px; border-bottom: 1px solid #e2e8f0; vertical-align: middle; }}
        tr:hover {{ background: #f8fafc; }}
        .badge {{ display: inline-block; font-size: 0.72rem; padding: 2px 8px; border-radius: 6px; font-weight: 700; margin-bottom: 4px; }}
        .badge-phd {{ background: #ede9fe; color: #5b21b6; }}
        .badge-pharma {{ background: #fae8ff; color: #86198f; }}
        .badge-ricerca {{ background: #dcfce7; color: #166534; }}
        .regione {{ display: inline-block; background: #e0f2fe; color: #0369a1; font-size: 0.74rem; padding: 2px 8px; border-radius: 99px; margin-top: 4px; font-weight: 600; }}
        .titolo {{ font-weight: 600; margin-bottom: 4px; color: #0f172a; }}
        .requisito {{ font-size: 0.83rem; color: #059669; font-weight: 500; }}
        .scadenza {{ font-weight: 600; color: #dc2626; white-space: nowrap; font-size: 0.88rem; }}
        .btn {{ display: inline-block; background: #2563eb; color: white; text-decoration: none; padding: 8px 14px; border-radius: 6px; font-size: 0.84rem; font-weight: 600; white-space: nowrap; }}
        .btn:hover {{ background: #1d4ed8; }}
        .grid-cards {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(250px, 1fr)); gap: 12px; margin-top: 10px; }}
        .card-link {{ display: block; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px; padding: 12px 14px; text-decoration: none; color: #0f172a; transition: all 0.15s; }}
        .card-link:hover {{ border-color: #2563eb; background: #eff6ff; transform: translateY(-1px); }}
        .card-title {{ font-weight: 700; font-size: 0.92rem; margin-bottom: 3px; }}
        .card-sub {{ font-size: 0.78rem; color: #64748b; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>🧬 Monitor Opportunità Junior, Dottorati & Pharma — Francesca Bizzocchi</h1>
        <div class="meta">
            <strong>Profilo:</strong> Biologa Abilitata (LM-6) &bull; Master in Patologia Molecolare Predittiva in Oncologia (UniTO) &bull; NGS, PCR/FISH, Colture hPSC 2D/3D, Microscopia Confocale<br>
            <strong>Target:</strong> Bandi di Dottorato (PhD), Borse/Assegni Atenei & IRCCS (Gazzetta Ufficiale / CNR), Posizioni Junior Pharma/Biotech (Nord, Centro, Lazio, Campania e Abruzzo)<br>
            <strong>Ultimo aggiornamento automatico:</strong> {ora_aggiornamento} ({contatore_valide} opportunità trovate)
        </div>

        <div class="filter-bar">
            <span style="font-size:0.82rem; font-weight:700; color:#475569; margin-right:4px;">FILTRA RISULTATI:</span>
            <button class="fbtn active" onclick="filtraTabella('tutti', this)">Tutti ({contatore_valide})</button>
            <button class="fbtn" onclick="filtraTabella('phd', this)">🎓 Dottorati (PhD)</button>
            <button class="fbtn" onclick="filtraTabella('ricerca', this)">🔬 Atenei & Ricerca</button>
            <button class="fbtn" onclick="filtraTabella('pharma', this)">💊 Pharma & Biotech</button>
        </div>

        <table>
            <thead>
                <tr>
                    <th>Categoria / Ente</th>
                    <th>Posizione e Pertinenza CV</th>
                    <th>Scadenza</th>
                    <th>Link</th>
                </tr>
            </thead>
            <tbody>
                {righe_html}
            </tbody>
        </table>

        <h2>💊 Principali Pharma & Biotech — Siti Ufficiali (Sito Principale)</h2>
        <div class="grid-cards">
            <a href="https://www.chiesi.com/it/lavora-con-noi.html" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Chiesi Farmaceutici ↗</div>
                <div class="card-sub">Parma &bull; R&D, Biotech, Quality, Clinical</div>
            </a>
            <a href="https://www.menarini.com/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Gruppo Menarini ↗</div>
                <div class="card-sub">Firenze / Bologna / L'Aquila &bull; Sito Ufficiale</div>
            </a>
            <a href="https://www.zambon.com/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Zambon ↗</div>
                <div class="card-sub">Milano / Vicenza &bull; Sito Ufficiale</div>
            </a>
            <a href="https://www.alfasigma.com/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Alfasigma ↗</div>
                <div class="card-sub">Bologna / Alanno (PE) / Pomezia &bull; Sito Ufficiale</div>
            </a>
            <a href="https://www.dompe.com/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Dompé Farmaceutici ↗</div>
                <div class="card-sub">Milano / L'Aquila / Napoli &bull; Sito Ufficiale</div>
            </a>
            <a href="https://www.recordati.com/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Recordati ↗</div>
                <div class="card-sub">Milano &bull; Sito Ufficiale</div>
            </a>
            <a href="https://diasorin.com/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">DiaSorin ↗</div>
                <div class="card-sub">Piemonte / Lombardia &bull; Diagnostica Molecolare</div>
            </a>
            <a href="https://www.roche.it/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Roche Italia ↗</div>
                <div class="card-sub">Monza / Roma &bull; Sito Ufficiale</div>
            </a>
            <a href="https://www.thermofisher.com/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Thermo Fisher Scientific ↗</div>
                <div class="card-sub">Monza / Milano &bull; NGS & Biologia Molecolare</div>
            </a>
            <a href="https://www.eurofins.it/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Eurofins Italia / Genoma ↗</div>
                <div class="card-sub">Milano / Roma &bull; Genomica & Analisi</div>
            </a>
            <a href="https://www.novartis.com/it-it" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Novartis Italia ↗</div>
                <div class="card-sub">Milano / Torre Annunziata (NA) &bull; Sito Ufficiale</div>
            </a>
            <a href="https://www.sanofi.it/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Sanofi Italia ↗</div>
                <div class="card-sub">Milano / Anagni (FR) / Scoppito (AQ) &bull; Sito Ufficiale</div>
            </a>
            <a href="https://www.angelinipharma.com/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Angelini Pharma ↗</div>
                <div class="card-sub">Roma / Ancona &bull; Sito Ufficiale</div>
            </a>
        </div>

        <h2>🎓 Principali Atenei & Portale Bandi — Siti Ufficiali</h2>
        <div class="grid-cards">
            <a href="https://www.unipr.it/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Università di Parma (UniPR) ↗</div>
                <div class="card-sub">Sito Ufficiale &bull; Area Dottorati & Bandi</div>
            </a>
            <a href="https://www.unimore.it/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Univ. Modena e Reggio Emilia (UNIMORE) ↗</div>
                <div class="card-sub">Sito Ufficiale &bull; Area Dottorati & Bandi</div>
            </a>
            <a href="https://www.unibo.it/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Università di Bologna (UniBO) ↗</div>
                <div class="card-sub">Sito Ufficiale &bull; Area Dottorati & Bandi</div>
            </a>
            <a href="https://www.unito.it/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Università di Torino (UniTO) ↗</div>
                <div class="card-sub">Sito Ufficiale &bull; Area Dottorati & Bandi</div>
            </a>
            <a href="https://www.unimi.it/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Università Statale di Milano (UniMI) ↗</div>
                <div class="card-sub">Sito Ufficiale &bull; Area Dottorati & Bandi</div>
            </a>
            <a href="https://www.unipd.it/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Università di Padova (UniPD) ↗</div>
                <div class="card-sub">Sito Ufficiale &bull; Area Dottorati & Bandi</div>
            </a>
            <a href="https://www.uniroma1.it/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Sapienza Università di Roma ↗</div>
                <div class="card-sub">Lazio &bull; Sito Ufficiale</div>
            </a>
            <a href="https://www.unina.it/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Univ. Federico II di Napoli ↗</div>
                <div class="card-sub">Campania &bull; Sito Ufficiale</div>
            </a>
            <a href="https://www.unich.it/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Univ. Chieti-Pescara (Ud'A) ↗</div>
                <div class="card-sub">Abruzzo &bull; Sito Ufficiale</div>
            </a>
            <a href="https://bandi.mur.gov.it/" target="_blank" rel="noopener noreferrer" class="card-link">
                <div class="card-title">Portale Nazionale MUR Bandi ↗</div>
                <div class="card-sub">Tutti i Dottorati, Assegni e Borse in Italia</div>
            </a>
        </div>
    </div>

    <script>
        function filtraTabella(categoria, btn) {{
            document.querySelectorAll('.fbtn').forEach(b => b.classList.remove('active'));
            btn.classList.add('active');
            document.querySelectorAll('.riga-bando').forEach(riga => {{
                if (categoria === 'tutti' || riga.dataset.categoria === categoria) {{
                    riga.style.display = '';
                }} else {{
                    riga.style.display = 'none';
                }}
            }});
        }}
    </script>
</body>
</html>"""

    with open("index.html", "w", encoding="utf-8") as f:
        f.write(html)

# ==========================================
# ESECUZIONE PRINCIPALE
# ==========================================
if __name__ == "__main__":
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    voci = scarica_fonti()
    opportunita_approvate = filtra_con_ai(client, voci)
    genera_html(opportunita_approvate)
    print(f"Completato! Analizzate {len(voci)} voci, selezionate {len(opportunita_approvate)} opportunità.")
