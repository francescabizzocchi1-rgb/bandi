import os
import re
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

# Fonti pubbliche: Dottorati, Ricerca Universitaria, CNR, Pharma/Biotech
FEED_PUBBLICI = [
    ("EURAXESS - Dottorati & Ricerca Italia", "https://euraxess.ec.europa.eu/jobs/search/rss?f%5B0%5D=job_country%3A310"),
    ("CNR - Bandi e Borse di Ricerca", "https://www.urp.cnr.it/rss/bandi.xml"),
    ("Chiesi Farmaceutici - Careers", "https://jobs.chiesi.com/services/rss/job/"),
    ("Chiesi Farmaceutici - Sitemap", "https://jobs.chiesi.com/sitemap.xml"),
    ("Bandi Dottorato & Assegni Biologia", "https://www.careerjet.it/rss?s=dottorato+OR+assegno+ricerca+biologia&l=Italia"),
    ("Pharma & Biotech Junior (R&D / QC / NGS)", "https://www.careerjet.it/rss?s=biologo+farmaceutica+OR+molecular+biology+junior&l=Italia"),
    ("Gazzetta Ufficiale - Concorsi (Estrazione link diretto)", "https://www.gazzettaufficiale.it/rss/S4"),
]

# ==========================================
# 2. ESTRAZIONE LINK DIRETTO AL BANDO (NO GAZZETTA UFFICIALE)
# ==========================================
DOMINI_DA_ESCLUDERE = (
    "gazzettaufficiale.it", "normattiva.it", "governo.it", "w3.org",
    "schema.org", "google.com", "facebook.com", "twitter.com", "x.com",
    "linkedin.com", "youtube.com", "instagram.com", "ipzs.it"
)

def estrai_url_istituzionale(testo_html):
    urls = re.findall(r'https?://[^\s"\'<>()]+', testo_html)
    for u in urls:
        u_clean = u.rstrip(".,;:")
        dominio = urllib.parse.urlparse(u_clean).netloc.lower()
        if dominio and not any(escl in dominio for escl in DOMINI_DA_ESCLUDERE):
            return u_clean
    return None

def risolvi_link_diretto(link_originale, descrizione, headers):
    link_da_desc = estrai_url_istituzionale(descrizione)
    if link_da_desc and "gazzettaufficiale.it" in link_originale:
        return link_da_desc

    if "gazzettaufficiale.it" in link_originale:
        try:
            req = urllib.request.Request(link_originale, headers=headers)
            with urllib.request.urlopen(req, timeout=8) as resp:
                pagina_gu = resp.read().decode("utf-8", errors="ignore")
            link_diretto = estrai_url_istituzionale(pagina_gu)
            return link_diretto
        except Exception:
            return None

    return link_originale

# ==========================================
# 3. RACCOLTA DATI DA FEED RSS E SITEMAP CARRIERE
# ==========================================
def scarica_fonti():
    voci = []
    headers = {"User-Agent": "Mozilla/5.0"}

    for fonte, url in FEED_PUBBLICI:
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as resp:
                xml_data = resp.read()
            root = ET.fromstring(xml_data)

            items = root.findall(".//item")
            if items:
                limite = 25 if "gazzettaufficiale" in url else 45
                for item in items[:limite]:
                    titolo = (item.findtext("title") or "").strip()
                    link_raw = (item.findtext("link") or "").strip()
                    desc_raw = item.findtext("description") or ""
                    desc_clean = " ".join(re.sub(r"<[^>]+>", " ", desc_raw).split())[:450]
                    pub_date = (item.findtext("pubDate") or "").strip()

                    if "gazzettaufficiale" in link_raw:
                        parole_chiave_gu = ["biolog", "ricerc", "dottorat", "oncolog", "molecol", "genomic", "sanitar", "universit", "laborator", "borsa", "assegno"]
                        if not any(k in (titolo + " " + desc_clean).lower() for k in parole_chiave_gu):
                            continue

                    link_finale = risolvi_link_diretto(link_raw, desc_raw, headers)
                    if not link_finale or "gazzettaufficiale.it" in link_finale:
                        continue

                    voci.append({
                        "fonte": fonte,
                        "titolo": titolo,
                        "descrizione": desc_clean,
                        "data_pubblicazione": pub_date,
                        "link": link_finale
                    })
                continue

            urls = root.findall(".//{http://www.sitemaps.org/schemas/sitemap/0.9}loc")
            for u in urls[:80]:
                loc = (u.text or "").strip()
                if "/job/" in loc:
                    slug = urllib.parse.unquote(loc.split("/job/")[-1]).replace("-", " ").replace("/", " ")
                    voci.append({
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
    categoria: str      # "Dottorato (PhD)", "Ricerca / Atenei" oppure "Pharma / Biotech"
    ente: str
    regione: str
    titolo: str
    motivo_breve: str
    scadenza: str
    link: str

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
            if any(k in testo for k in ["dottorat", "phd", "doctoral"]):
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

    prompt = f"""
    Oggi è il {oggi}. Analizza questo elenco di bandi e offerte di lavoro (già dotati di link diretto al bando/annuncio) e seleziona SOLO quelli adatti al profilo junior della candidata.

    PROFILO CANDIDATA:
    {PROFILO_CV}

    REGIONI AMMESSE:
    {regioni_str} (includi Lazio, Campania e Abruzzo oltre alle regioni del Nord e Centro; includi anche bandi nazionali o senza città specificata se in Italia; escludi sedi esclusivamente in altre regioni non elencate).

    REGOLE DI SELEZIONE:
    1. PRIORITÀ MASSIMA:
       - Bandi di Dottorato (PhD) in ambito biomedico, oncologico, biologia molecolare/cellulare, genomica, biotecnologie o nanomedicina.
       - Bandi di Atenei, IRCCS e CNR per borse di ricerca, assegni di ricerca o ricercatore sanitario junior aperti a LM-6.
       - Posizioni Pharma/Biotech entry-level o junior (R&D Scientist Junior, Molecular Diagnostics, QC/QA Analyst, Clinical Research/CTA/CRA junior, Medical Affairs junior, Field Application Specialist, Graduate Program).
    2. ESCLUSIONI RIGIDE: Escludi posizioni Senior/Manager/Director, escludi concorsi per Dirigente Biologo che richiedono obbligatoriamente 4 anni di Scuola di Specializzazione (a meno che non basti la LM-6), ed escludi ruoli per Medici, Infermieri, Ingegneri o amministrativi.
    3. CATEGORIA: Imposta 'categoria' esattamente su uno di questi tre valori:
       - "Dottorato (PhD)"
       - "Ricerca / Atenei"
       - "Pharma / Biotech"
    4. Deduci 'ente' (nome dell'Università, IRCCS, CNR o Azienda Pharma) e 'regione' (es. "Emilia-Romagna", "Lazio", "Campania", "Abruzzo", "Piemonte", "Lombardia", o "Nazionale / Varie").
    5. Estrai 'scadenza' in formato YYYY-MM-DD se presente, altrimenti scrivi "Aperta / Vedi link".
    6. Usa esattamente il campo 'link' fornito nei dati in ingresso.
    7. In 'motivo_breve' scrivi max 12 parole sul perché è adatto al suo CV (es. "Dottorato Oncologia Molecolare / NGS - LM-6").

    ELENCO OPPORTUNITÀ DA ANALIZZARE:
    {json.dumps(voci_grezze, ensure_ascii=False)}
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
            print("Filtraggio AI completato con successo!")
            return dati.get("opportunita", [])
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
    for item in lista_filtrata:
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
            <td><a href="{item['link']}" target="_blank" class="btn">Vai al Bando ↗</a></td>
        </tr>
        """

    if not righe_html:
        righe_html = (
            '<tr><td colspan="4" style="text-align:center; padding: 30px; color: #64748b;">'
            'Nessun nuovo bando con link diretto pubblicato nei flussi odierni. '
            'Consulta le bacheche ufficiali Pharma e Atenei qui sotto per i bandi aperti!'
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
            <strong>Target:</strong> Bandi di Dottorato (PhD), Borse/Assegni Atenei & IRCCS, Posizioni Junior Pharma/Biotech (Nord, Centro, Lazio, Campania e Abruzzo)<br>
            <strong>Ultimo aggiornamento automatico:</strong> {ora_aggiornamento} ({len(lista_filtrata)} bandi/offerte con link diretto)
        </div>

        <div class="filter-bar">
            <span style="font-size:0.82rem; font-weight:700; color:#475569; margin-right:4px;">FILTRA RISULTATI:</span>
            <button class="fbtn active" onclick="filtraTabella('tutti', this)">Tutti ({len(lista_filtrata)})</button>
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
                    <th>Link Diretto</th>
                </tr>
            </thead>
            <tbody>
                {righe_html}
            </tbody>
        </table>

        <h2>💊 Principali Pharma & Biotech — Sezione "Lavora con noi"</h2>
        <div class="grid-cards">
            <a href="https://www.chiesi.com/it/lavora-con-noi.html" target="_blank" class="card-link">
                <div class="card-title">Chiesi Farmaceutici ↗</div>
                <div class="card-sub">Parma &bull; R&D, Biotech, Quality, Clinical</div>
            </a>
            <a href="https://diasoringroup.com/it/carriere" target="_blank" class="card-link">
                <div class="card-title">DiaSorin ↗</div>
                <div class="card-sub">Piemonte / Lombardia &bull; Diagnostica Molecolare & Oncologia</div>
            </a>
            <a href="https://www.roche.it/lavora-con-noi" target="_blank" class="card-link">
                <div class="card-title">Roche Italia ↗</div>
                <div class="card-sub">Monza / Roma &bull; Oncologia, Diagnostics & NGS</div>
            </a>
            <a href="https://www.menarini.com/it-it/lavora-con-noi" target="_blank" class="card-link">
                <div class="card-title">Gruppo Menarini ↗</div>
                <div class="card-sub">Firenze / Bologna / L'Aquila &bull; R&D Oncologia & Pharma</div>
            </a>
            <a href="https://www.recordati.com/it/persone/lavora-con-noi/" target="_blank" class="card-link">
                <div class="card-title">Recordati ↗</div>
                <div class="card-sub">Milano &bull; Ricerca & Sviluppo Farmaceutico</div>
            </a>
            <a href="https://www.zambon.com/it/persone/lavora-con-noi" target="_blank" class="card-link">
                <div class="card-title">Zambon ↗</div>
                <div class="card-sub">Milano / Vicenza &bull; R&D & Quality Control</div>
            </a>
            <a href="https://www.alfasigma.com/it/lavora-con-noi/" target="_blank" class="card-link">
                <div class="card-title">Alfasigma ↗</div>
                <div class="card-sub">Bologna / Alanno (PE) / Pomezia &bull; Pharma & R&D</div>
            </a>
            <a href="https://www.dompe.com/it/persone/opportunita-di-carriera/" target="_blank" class="card-link">
                <div class="card-title">Dompé Farmaceutici ↗</div>
                <div class="card-sub">Milano / L'Aquila / Napoli &bull; Biotech & Ricerca Clinica</div>
            </a>
            <a href="https://jobs.thermofisher.com/global/en/c/italy-jobs" target="_blank" class="card-link">
                <div class="card-title">Thermo Fisher Scientific ↗</div>
                <div class="card-sub">Monza / Milano &bull; NGS, Biologia Molecolare & Lab</div>
            </a>
            <a href="https://www.eurofins.it/lavora-con-noi/" target="_blank" class="card-link">
                <div class="card-title">Eurofins BioPharma / Genoma ↗</div>
                <div class="card-sub">Milano / Roma &bull; Genomica, NGS & Analisi</div>
            </a>
            <a href="https://www.novartis.com/it-it/carriere" target="_blank" class="card-link">
                <div class="card-title">Novartis Italia ↗</div>
                <div class="card-sub">Milano / Torre Annunziata (NA) &bull; Oncologia & Pharma</div>
            </a>
            <a href="https://www.linkedin.com/jobs/search/?keywords=Biologo%20OR%20NGS%20OR%20Molecular%20Biology%20Junior&location=Italia&f_E=1%2C2" target="_blank" class="card-link">
                <div class="card-title">LinkedIn Pharma Junior ↗</div>
                <div class="card-sub">Filtro automatico Entry-Level Italia</div>
            </a>
        </div>

        <h2>🎓 Bandi Dottorato & Ricerca — Principali Atenei</h2>
        <div class="grid-cards">
            <a href="https://www.unipr.it/didattica/post-laurea/dottorati-di-ricerca" target="_blank" class="card-link">
                <div class="card-title">Università di Parma (UniPR) ↗</div>
                <div class="card-sub">Bandi Dottorato di Ricerca & Assegni</div>
            </a>
            <a href="https://www.unimore.it/didattica/dottorati.html" target="_blank" class="card-link">
                <div class="card-title">Univ. Modena e Reggio Emilia (UNIMORE) ↗</div>
                <div class="card-sub">Dottorati & Borse Scienze della Vita</div>
            </a>
            <a href="https://www.unibo.it/it/didattica/dottorati" target="_blank" class="card-link">
                <div class="card-title">Università di Bologna (UniBO) ↗</div>
                <div class="card-sub">Dottorati di Ricerca & Bandi Biomedici</div>
            </a>
            <a href="https://www.unito.it/didattica/dottorati-di-ricerca" target="_blank" class="card-link">
                <div class="card-title">Università di Torino (UniTO) ↗</div>
                <div class="card-sub">Dottorati Oncologia & Scienze Biomediche</div>
            </a>
            <a href="https://www.unimi.it/it/corsi/corsi-post-laurea-e-formazione-continua/dottorati-di-ricerca-phd" target="_blank" class="card-link">
                <div class="card-title">Università Statale di Milano (UniMI) ↗</div>
                <div class="card-sub">Bandi PhD & Assegni di Ricerca</div>
            </a>
            <a href="https://www.unipd.it/dottorato" target="_blank" class="card-link">
                <div class="card-title">Università di Padova (UniPD) ↗</div>
                <div class="card-sub">Bandi Dottorato & Ricerca Molecolare</div>
            </a>
            <a href="https://www.uniroma1.it/it/pagina/dottorati-di-ricerca" target="_blank" class="card-link">
                <div class="card-title">Sapienza Università di Roma ↗</div>
                <div class="card-sub">Lazio &bull; Bandi Dottorato Area Biomedica</div>
            </a>
            <a href="https://www.unina.it/didattica/post-laurea/dottorati-di-ricerca" target="_blank" class="card-link">
                <div class="card-title">Univ. Federico II di Napoli ↗</div>
                <div class="card-sub">Campania &bull; Dottorati Oncologia & Biologia</div>
            </a>
            <a href="https://www.unich.it/didattica/post-lauream/dottorati-di-ricerca" target="_blank" class="card-link">
                <div class="card-title">Univ. Chieti-Pescara (Ud'A) ↗</div>
                <div class="card-sub">Abruzzo &bull; Dottorati Scienze Biomediche</div>
            </a>
            <a href="https://bandi.miur.it/" target="_blank" class="card-link">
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
    print(f"Completato! Analizzate {len(voci)} voci con link diretto, selezionate {len(opportunita_approvate)} opportunità.")
