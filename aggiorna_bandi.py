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
    "Lazio", "Liguria", "Friuli-Venezia Giulia", "Trentino-Alto Adige",
    "Umbria", "Marche", "Valle d'Aosta"
]

PROFILO_CV = (
    "Francesca Bizzocchi - Biologa abilitata (Sez. A), Laurea Magistrale LM-6 in Scienze Biomolecolari, "
    "Genomiche e Cellulari (UniPR, 2025) e Master di I livello in Patologia Molecolare Predittiva in Oncologia "
    "(UniTO, in corso fino a marzo 2027). Profilo JUNIOR / ENTRY-LEVEL. "
    "Competenze tecniche: NGS (Next-Generation Sequencing), estrazione acidi nucleici (DNA, RNA, miRNA), "
    "microdissezione, PCR, FISH, caratterizzazione molecolare tumori solidi, colture cellulari sterili hPSC (2D/3D), "
    "immunofluorescenza e microscopia confocale, sperimentazione in vivo, nanomateriali, preparazioni galeniche, "
    "analisi dati (ImageJ, MATLAB, GraphPad Prism 9), Inglese fluente."
)

# Flussi pubblici: Enti/Concorsi + Ricerca + Pharma/Biotech (es. Chiesi)
FEED_PUBBLICI = [
    ("Gazzetta Ufficiale - Concorsi", "https://www.gazzettaufficiale.it/rss/S4"),
    ("CNR - Bandi e Concorsi", "https://www.urp.cnr.it/rss/bandi.xml"),
    ("EURAXESS - Ricerca & PhD Italia", "https://euraxess.ec.europa.eu/jobs/search/rss?f%5B0%5D=job_country%3A310"),
    ("Chiesi Farmaceutici - Careers", "https://jobs.chiesi.com/services/rss/job/"),
    ("Chiesi Farmaceutici - Sitemap", "https://jobs.chiesi.com/sitemap.xml"),
    ("Pharma & Biotech Italia (Junior/R&D/QC)", "https://www.careerjet.it/rss?s=biologo+farmaceutica+junior&l=Italia"),
    ("Ricerca Molecolare & Oncologia Italia", "https://www.careerjet.it/rss?s=biologia+molecolare+ricercatore&l=Italia"),
]

# ==========================================
# 2. RACCOLTA DATI DA FEED RSS E SITEMAP CARRIERE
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

            # Caso 1: Standard RSS (<item>)
            items = root.findall(".//item")
            if items:
                for item in items[:45]:
                    titolo = item.findtext("title") or ""
                    link = item.findtext("link") or ""
                    desc = re.sub(r"<[^>]+>", " ", item.findtext("description") or "")
                    pub_date = item.findtext("pubDate") or ""
                    voci.append({
                        "fonte": fonte,
                        "titolo": titolo.strip(),
                        "descrizione": " ".join(desc.split())[:450],
                        "data_pubblicazione": pub_date.strip(),
                        "link": link.strip()
                    })
                continue

            # Caso 2: Sitemap XML aziendale (es. Chiesi /url/loc)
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
# 3. FILTRAGGIO CON GEMINI + PARACADUTE LOCALE
# ==========================================
class OpportunitaTrovata(BaseModel):
    categoria: str      # "Pubblico / Ricerca" oppure "Pharma / Biotech"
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
        "scientist", "graduate", "junior", "borsa", "assegno", "dottorato", "phd", "chiesi"
    ]
    parole_escludi = [
        "dirigente medico", "infermier", "ostetric", "fisioterap", "amministrativ",
        "ingegner", "contabil", "autista", "operaio", "manutent", "senior manager", "director"
    ]
    risultati = []
    for v in voci_grezze:
        testo = (v["titolo"] + " " + v["descrizione"]).lower()
        if any(p in testo for p in parole_include) and not any(e in testo for e in parole_escludi):
            is_pharma = any(k in (v["fonte"] + " " + testo).lower() for k in ["chiesi", "pharma", "farmaceut", "biotech", "careerjet", "quality", "r&d"])
            risultati.append({
                "categoria": "Pharma / Biotech" if is_pharma else "Pubblico / Ricerca",
                "ente": v["fonte"],
                "regione": "Italia (Vedi annuncio)",
                "titolo": v["titolo"],
                "motivo_breve": "In linea con profilo Junior LM-6 / Biologia Molecolare",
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
    Oggi è il {oggi}. Analizza questo elenco di annunci e bandi estratti da fonti pubbliche e portali carriere Pharma, e seleziona SOLO quelli adatti al profilo junior della candidata.

    PROFILO CANDIDATA:
    {PROFILO_CV}

    REGIONI AMMESSE:
    {regioni_str} (includi anche posizioni nazionali o senza città specificata se in Italia, escludi sedi esclusivamente al Sud/Isole).

    REGOLE DI SELEZIONE (MOLTO IMPORTANTI):
    1. TARGET JUNIOR: Seleziona borse di studio, assegni di ricerca, dottorati (PhD), ricercatore sanitario junior, tecnico/biologo di laboratorio (aperto a LM-6), e posizioni Pharma/Biotech entry-level o junior (es. R&D Scientist Junior, QC/QA Analyst, Clinical Research/CTA/CRA junior, Medical Affairs/MSL junior, Field Application Specialist, Graduate Program, Stage extracurriculare).
    2. ESCLUSIONI RIGIDE: Escludi posizioni Senior/Manager/Director (che richiedono 3-5+ anni di esperienza), escludi concorsi per Dirigente Biologo che richiedono obbligatoriamente 4 anni di Scuola di Specializzazione (a meno che non basti la LM-6), ed escludi ruoli per Medici, Infermieri, Ingegneri o profili non scientifici.
    3. CATEGORIA: Imposta 'categoria' esattamente su "Pharma / Biotech" (per aziende farmaceutiche/biotech/CRO come Chiesi, ecc.) oppure "Pubblico / Ricerca" (per Ospedali, IRCCS, Università, CNR, Gazzetta Ufficiale).
    4. Deduci 'ente' (es. "Chiesi Farmaceutici", "CNR", "AOU...", ecc.) e 'regione' (es. "Emilia-Romagna", "Lombardia", "Piemonte", o "Nazionale / Varie").
    5. Estrai 'scadenza' in formato YYYY-MM-DD se presente, altrimenti scrivi "Aperta / Vedi link".
    6. Usa esattamente il 'link' fornito nei dati in ingresso.
    7. In 'motivo_breve' scrivi max 12 parole sul perché è adatto al suo CV (es. "Junior R&D / Biologia Molecolare - LM-6" oppure "Borsa ricerca oncologia/NGS - LM-6").

    ELENCO ANNUNCI DA ANALIZZARE:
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
# 4. GENERAZIONE PAGINA HTML
# ==========================================
def genera_html(lista_filtrata):
    ora_aggiornamento = datetime.now().strftime("%d/%m/%Y alle %H:%M")

    righe_html = ""
    for item in lista_filtrata:
        is_pharma = "pharma" in item.get("categoria", "").lower()
        badge_class = "badge-pharma" if is_pharma else "badge-pubblico"
        icona_cat = "💊" if is_pharma else "🏛️"

        righe_html += f"""
        <tr>
            <td>
                <span class="badge {badge_class}">{icona_cat} {item['categoria']}</span><br>
                <strong>{item['ente']}</strong><br>
                <span class="regione">{item['regione']}</span>
            </td>
            <td>
                <div class="titolo">{item['titolo']}</div>
                <div class="requisito">🧬 {item['motivo_breve']}</div>
            </td>
            <td class="scadenza">{item['scadenza']}</td>
            <td><a href="{item['link']}" target="_blank" class="btn">Apri Offerta ↗</a></td>
        </tr>
        """

    if not righe_html:
        righe_html = (
            '<tr><td colspan="4" style="text-align:center; padding: 30px; color: #64748b;">'
            'Nessun nuovo annuncio nei flussi RSS odierni. Usa i pulsanti rapidi qui sopra per controllare direttamente '
            'le bacheche carriere di Chiesi, LinkedIn Pharma e inPA. Prossimo aggiornamento automatico domani mattina.'
            '</td></tr>'
        )

    html = f"""<!DOCTYPE html>
<html lang="it">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Career & Bandi Monitor — Francesca Bizzocchi (LM-6)</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f1f5f9; color: #1e293b; margin: 0; padding: 20px; }}
        .container {{ max-width: 1150px; margin: 0 auto; background: white; padding: 28px; border-radius: 14px; box-shadow: 0 4px 12px rgba(0,0,0,0.08); }}
        h1 {{ margin-top: 0; color: #0f172a; font-size: 1.55rem; }}
        .meta {{ color: #475569; font-size: 0.9rem; margin-bottom: 18px; padding-bottom: 15px; border-bottom: 1px solid #e2e8f0; line-height: 1.6; }}
        .quick-links {{ display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 24px; padding: 14px; background: #f8fafc; border-radius: 10px; border: 1px solid #e2e8f0; align-items: center; }}
        .quick-label {{ font-size: 0.82rem; font-weight: 700; color: #334155; text-transform: uppercase; margin-right: 6px; }}
        .qbtn {{ display: inline-block; background: white; color: #1e293b; border: 1px solid #cbd5e1; text-decoration: none; padding: 6px 12px; border-radius: 6px; font-size: 0.82rem; font-weight: 600; transition: all 0.15s; }}
        .qbtn:hover {{ background: #2563eb; color: white; border-color: #2563eb; }}
        table {{ width: 100%; border-collapse: collapse; margin-top: 8px; }}
        th {{ background: #f8fafc; text-align: left; padding: 12px; font-size: 0.82rem; text-transform: uppercase; color: #475569; border-bottom: 2px solid #e2e8f0; }}
        td {{ padding: 14px 12px; border-bottom: 1px solid #e2e8f0; vertical-align: middle; }}
        tr:hover {{ background: #f8fafc; }}
        .badge {{ display: inline-block; font-size: 0.72rem; padding: 2px 8px; border-radius: 6px; font-weight: 700; margin-bottom: 4px; }}
        .badge-pharma {{ background: #fae8ff; color: #86198f; }}
        .badge-pubblico {{ background: #dcfce7; color: #166534; }}
        .regione {{ display: inline-block; background: #e0f2fe; color: #0369a1; font-size: 0.74rem; padding: 2px 8px; border-radius: 99px; margin-top: 4px; font-weight: 600; }}
        .titolo {{ font-weight: 600; margin-bottom: 4px; color: #0f172a; }}
        .requisito {{ font-size: 0.83rem; color: #059669; font-weight: 500; }}
        .scadenza {{ font-weight: 600; color: #dc2626; white-space: nowrap; font-size: 0.88rem; }}
        .btn {{ display: inline-block; background: #2563eb; color: white; text-decoration: none; padding: 8px 14px; border-radius: 6px; font-size: 0.84rem; font-weight: 600; white-space: nowrap; }}
        .btn:hover {{ background: #1d4ed8; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>🧬 Monitor Opportunità Junior — Biologia Molecolare & Pharma</h1>
        <div class="meta">
            <strong>Profilo:</strong> Biologa Abilitata (LM-6) &bull; Master in Patologia Molecolare Predittiva in Oncologia &bull; Competenze NGS, Colture hPSC 2D/3D, PCR/FISH<br>
            <strong>Target:</strong> Posizioni Junior / Entry-Level (Borse, Assegni, PhD, R&D Pharma, QC/QA, Clinical Research) &bull; Nord e Centro Italia<br>
            <strong>Ultimo aggiornamento automatico:</strong> {ora_aggiornamento} ({len(lista_filtrata)} opportunità trovate)
        </div>

        <div class="quick-links">
            <span class="quick-label">Ricerca Diretta 1-Clic:</span>
            <a href="https://jobs.chiesi.com/search/?createNewAlert=false&q=&locationsearch=Parma" target="_blank" class="qbtn">💊 Chiesi Farmaceutici (Parma) ↗</a>
            <a href="https://www.linkedin.com/jobs/search/?keywords=Biologo%20OR%20Molecular%20Biology%20OR%20QC%20Analyst&location=Emilia-Romagna%2C%20Italia&f_E=1%2C2" target="_blank" class="qbtn">💼 LinkedIn Pharma Junior (Emilia-Romagna) ↗</a>
            <a href="https://www.linkedin.com/jobs/search/?keywords=Oncology%20OR%20NGS%20OR%20R%26D%20Scientist%20Junior&location=Italia&f_E=1%2C2" target="_blank" class="qbtn">🔬 LinkedIn Biotech/NGS Junior (Italia) ↗</a>
            <a href="https://www.inpa.gov.it/" target="_blank" class="qbtn">🏛️ Portale inPA Concorsi ↗</a>
        </div>

        <table>
            <thead>
                <tr>
                    <th>Settore / Ente</th>
                    <th>Posizione e Pertinenza CV</th>
                    <th>Scadenza</th>
                    <th>Link</th>
                </tr>
            </thead>
            <tbody>
                {righe_html}
            </tbody>
        </table>
    </div>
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
