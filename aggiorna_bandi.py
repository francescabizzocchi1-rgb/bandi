import os
import json
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from google import genai
from pydantic import BaseModel

# ==========================================
# 1. CONFIGURAZIONE PERSONALE
# ==========================================
REGIONI_TARGET = [
    "Valle d'Aosta", "Piemonte", "Liguria", "Lombardia",
    "Trentino-Alto Adige", "Veneto", "Friuli-Venezia Giulia",
    "Emilia-Romagna", "Toscana", "Umbria", "Marche", "Lazio"
]

LAUREA_TARGET = (
    "Laurea Magistrale LM-6 (Biologia - Scienze biomolecolari, genomiche e cellulari), "
    "lauree equipollenti/affini (Biotecnologie LM-9, Scienze della Nutrizione LM-61, L-13) "
    "e Master in Patologia Molecolare Predittiva in Oncologia"
)

FEED_RSS = [
    ("Gazzetta Ufficiale - Concorsi", "https://www.gazzettaufficiale.it/rss/S4"),
    ("CNR - Bandi e Concorsi", "https://www.urp.cnr.it/rss/bandi.xml"),
]

# ==========================================
# 2. RACCOLTA DATI DAI FEED PUBBLICI
# ==========================================
def scarica_feed_pubblici():
    voci = []
    headers = {"User-Agent": "Mozilla/5.0"}
    for fonte, url in FEED_RSS:
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=15) as resp:
                xml_data = resp.read()
            root = ET.fromstring(xml_data)
            for item in root.findall(".//item")[:50]:
                titolo = item.findtext("title") or ""
                link = item.findtext("link") or ""
                desc = item.findtext("description") or ""
                pub_date = item.findtext("pubDate") or ""
                voci.append({
                    "fonte": fonte,
                    "titolo": titolo.strip(),
                    "descrizione": desc.strip()[:450],
                    "data_pubblicazione": pub_date.strip(),
                    "link": link.strip()
                })
        except Exception as e:
            print(f"Avviso su fonte {fonte}: {e}")
    return voci

# ==========================================
# 3. FILTRAGGIO CON GEMINI (CON ATTESA + PARACADUTE)
# ==========================================
class BandoTrovato(BaseModel):
    ente: str
    regione: str
    titolo: str
    motivo_breve: str
    scadenza: str
    link: str

class ListaBandi(BaseModel):
    bandi: list[BandoTrovato]

def filtro_parole_chiave_riserva(voci_grezze):
    parole = ["biolog", "oncolog", "molecol", "genomic", "ricerc", "sanitar", "patolog", "biotecnolog", "laborator"]
    risultati = []
    for v in voci_grezze:
        testo = (v["titolo"] + " " + v["descrizione"]).lower()
        if any(p in testo for p in parole):
            risultati.append({
                "ente": v["fonte"],
                "regione": "Nazionale / Vedi bando",
                "titolo": v["titolo"],
                "motivo_breve": "Selezionato per parole chiave (Biologia/Ricerca)",
                "scadenza": "Vedi bando",
                "link": v["link"]
            })
    return risultati

def filtra_bandi_con_ai(client, voci_grezze):
    oggi = datetime.now().strftime("%d/%m/%Y")
    regioni_str = ", ".join(REGIONI_TARGET)

    if not voci_grezze:
        return []

    prompt = f"""
    Oggi è il {oggi}. Analizza questo elenco di avvisi ufficiali estratti da Gazzetta Ufficiale e CNR, e seleziona SOLO quelli compatibili con la candidata.

    PROFILO CANDIDATA:
    - Titolo: {LAUREA_TARGET}
    - Ambiti: Biologia, biologia molecolare, genomica, oncologia, anatomia patologica, ricerca biomedica, laboratorio analisi, dirigente biologo, ricercatore, assegno di ricerca, borsa di studio.
    - Regioni ammesse: {regioni_str} (includi anche bandi nazionali se la sede può essere in queste regioni).

    REGOLE:
    1. Escludi bandi per soli Medici, Infermieri, amministrativi, ingegneri o sedi esclusivamente nel Sud Italia/Isole.
    2. Deduci 'ente' e 'regione' dal testo (se nazionale o non specificata scrivi "Nazionale / Varie").
    3. Estrai la 'scadenza' nel formato YYYY-MM-DD se presente, altrimenti scrivi "Vedi bando".
    4. Usa esattamente il campo 'link' fornito nei dati in ingresso.
    5. In 'motivo_breve' indica in max 10 parole il profilo richiesto.

    ELENCO AVVISI:
    {json.dumps(voci_grezze, ensure_ascii=False)}
    """

    # Riprova fino a 4 volte aspettando che passi l'eventuale picco 503
    for tentativo in range(1, 5):
        try:
            print(f"Tentativo AI {tentativo}/4 con gemini-3.5-flash-lite...")
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=prompt,
                config={
                    "response_mime_type": "application/json",
                    "response_schema": ListaBandi,
                    "temperature": 0.1,
                },
            )
            dati = json.loads(response.text)
            print("Filtraggio AI completato con successo!")
            return dati.get("bandi", [])
        except Exception as e:
            print(f"Server occupato al tentativo {tentativo}: {e}")
            if tentativo < 4:
                time.sleep(20)

    print("Server Google molto congestionati: applico filtro locale di riserva.")
    return filtro_parole_chiave_riserva(voci_grezze)

# ==========================================
# 4. GENERAZIONE PAGINA HTML
# ==========================================
def genera_html(bandi_filtrati):
    ora_aggiornamento = datetime.now().strftime("%d/%m/%Y alle %H:%M")

    righe_html = ""
    for b in bandi_filtrati:
        righe_html += f"""
        <tr>
            <td><strong>{b['ente']}</strong><br><span class="regione">{b['regione']}</span></td>
            <td>
                <div class="titolo">{b['titolo']}</div>
                <div class="requisito">🧬 {b['motivo_breve']}</div>
            </td>
            <td class="scadenza">{b['scadenza']}</td>
            <td><a href="{b['link']}" target="_blank" class="btn">Apri Bando ↗</a></td>
        </tr>
        """

    if not righe_html:
        righe_html = (
            '<tr><td colspan="4" style="text-align:center; padding: 30px; color: #64748b;">'
            'Nessun nuovo bando per Biologia/Ricerca pubblicato nei flussi odierni di Gazzetta Ufficiale e CNR. '
            'La pagina si aggiornerà automaticamente domani mattina.'
            '</td></tr>'
        )

    html = f"""<!DOCTYPE html>
<html lang="it">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Monitor Bandi — LM-6 Biologia</title>
    <style>
        body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f4f6f9; color: #1e293b; margin: 0; padding: 20px; }}
        .container {{ max-width: 1100px; margin: 0 auto; background: white; padding: 25px; border-radius: 12px; box-shadow: 0 4px 6px -1px rgba(0,0,0,0.1); }}
        h1 {{ margin-top: 0; color: #0f172a; font-size: 1.6rem; }}
        .meta {{ color: #64748b; font-size: 0.9rem; margin-bottom: 20px; padding-bottom: 15px; border-bottom: 1px solid #e2e8f0; line-height: 1.5; }}
        table {{ width: 100%; border-collapse: collapse; margin-top: 10px; }}
        th {{ background: #f8fafc; text-align: left; padding: 12px; font-size: 0.85rem; text-transform: uppercase; color: #475569; border-bottom: 2px solid #e2e8f0; }}
        td {{ padding: 14px 12px; border-bottom: 1px solid #e2e8f0; vertical-align: middle; }}
        tr:hover {{ background: #f8fafc; }}
        .regione {{ display: inline-block; background: #e0f2fe; color: #0369a1; font-size: 0.75rem; padding: 2px 8px; border-radius: 99px; margin-top: 4px; font-weight: 600; }}
        .titolo {{ font-weight: 500; margin-bottom: 4px; }}
        .requisito {{ font-size: 0.82rem; color: #059669; font-weight: 500; }}
        .scadenza {{ font-weight: 600; color: #dc2626; white-space: nowrap; }}
        .btn {{ display: inline-block; background: #2563eb; color: white; text-decoration: none; padding: 8px 14px; border-radius: 6px; font-size: 0.85rem; font-weight: 500; white-space: nowrap; }}
        .btn:hover {{ background: #1d4ed8; }}
    </style>
</head>
<body>
    <div class="container">
        <h1>🧬 Bandi Selezionati — Biologia & Ricerca (Nord e Centro Italia)</h1>
        <div class="meta">
            <strong>Profilo:</strong> LM-6 Biologia (Scienze biomolecolari, genomiche e cellulari) &bull; Master in Patologia Molecolare Predittiva in Oncologia<br>
            <strong>Fonti monitorate:</strong> Gazzetta Ufficiale (4ª Serie Concorsi), CNR<br>
            <strong>Ultimo aggiornamento automatico:</strong> {ora_aggiornamento} ({len(bandi_filtrati)} bandi pertinenti trovati)
        </div>
        <table>
            <thead>
                <tr>
                    <th>Ente / Regione</th>
                    <th>Posizione e Requisiti</th>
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
    voci = scarica_feed_pubblici()
    bandi_approvati = filtra_bandi_con_ai(client, voci)
    genera_html(bandi_approvati)
    print(f"Completato! Analizzati {len(voci)} avvisi, selezionati {len(bandi_approvati)} bandi.")
