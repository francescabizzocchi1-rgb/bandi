import os
import json
from datetime import datetime
from google import genai
from google.genai import types
from pydantic import BaseModel

# ==========================================
# 1. CONFIGURAZIONE PERSONALE
# ==========================================
REGIONI_TARGET = [
    "Valle d'Aosta",
    "Piemonte",
    "Liguria",
    "Lombardia",
    "Trentino-Alto Adige",
    "Veneto",
    "Friuli-Venezia Giulia",
    "Emilia-Romagna",
    "Toscana",
    "Umbria",
    "Marche",
    "Lazio"
]

LAUREA_TARGET = (
    "Laurea Magistrale LM-6 (Biologia - Scienze biomolecolari, genomiche e cellulari), "
    "lauree equipollenti/affini (es. Biotecnologie LM-9, Scienze della Nutrizione LM-61, "
    "Biologia triennale L-13 se sufficiente) e Master in Patologia Molecolare Predittiva in Oncologia"
)

# ==========================================
# 2. RICERCA BANDI ATTIVI TRAMITE GEMINI + GOOGLE SEARCH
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

def cerca_bandi_con_ai(client):
    oggi = datetime.now().strftime("%d/%m/%Y")
    regioni_str = ", ".join(REGIONI_TARGET)
    
    prompt = f"""
    Oggi è il {oggi}. Cerca sul web (in particolare su inpa.gov.it, Gazzetta Ufficiale, siti di Aziende Sanitarie/Ospedaliere, IRCCS, CNR e Università) i concorsi pubblici, avvisi, borse di studio o assegni di ricerca ATTUALMENTE APERTI (con scadenza uguale o successiva al {oggi}).

    PROFILO DELLA CANDIDATA:
    - Titolo: {LAUREA_TARGET}
    - Ambiti prioritari: Biologia molecolare, genomica, oncologia, anatomia patologica, diagnostica molecolare, ricerca biomedica, laboratorio analisi, biobanche, dirigente biologo, ricercatore sanitario.
    - Regioni ammesse: {regioni_str}.

    REGOLE RIGIDE:
    1. Includi SOLO bandi non ancora scaduti (scadenza >= {oggi}) situati nelle regioni sopra indicate.
    2. Includi bandi per Biologi (LM-6), Biotecnologi (LM-9) o lauree equipollenti/affini, anche se richiedono iscrizione all'Ordine dei Biologi o Scuola di Specializzazione (segnalalo in 'motivo_breve').
    3. Escludi bandi esclusivamente per Medici, Infermieri, Farmacisti, Tecnici di Laboratorio (se non aperti anche ai laureati LM-6), Ingegneri o profili non scientifici/non attinenti.
    4. Fornisci l'URL diretto reale della pagina del bando o del portale inPA dove è pubblicato (non inventare link).
    5. Formatta 'scadenza' come YYYY-MM-DD (es. 2026-12-31) oppure 'N/D' se non indicata.
    6. In 'motivo_breve' scrivi max 12 parole sul requisito principale (es. "Dirigente Biologo - LM-6 + Specializzazione" oppure "Borsa ricerca oncologia - LM-6/LM-9").

    Trova quanti più bandi pertinenti e realmente attivi possibile (almeno 10-20 se disponibili).
    """

    response = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=prompt,
        config=types.GenerateContentConfig(
            tools=[{"google_search": {}}],
            response_mime_type="application/json",
            response_schema=ListaBandi,
            temperature=0.1,
        ),
    )
    
    dati = json.loads(response.text)
    return dati.get("bandi", [])

# ==========================================
# 3. GENERAZIONE PAGINA HTML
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
        righe_html = '<tr><td colspan="4" style="text-align:center; padding: 30px;">Nessun bando compatibile trovato al momento.</td></tr>'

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
            <strong>Regioni monitorate:</strong> Nord e Centro Italia (12 regioni)<br>
            <strong>Ultimo aggiornamento automatico:</strong> {ora_aggiornamento} ({len(bandi_filtrati)} bandi attivi trovati)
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
    bandi_approvati = cerca_bandi_con_ai(client)
    
    # Ordina per scadenza più vicina
    bandi_approvati.sort(key=lambda x: x.get("scadenza", "9999-99-99"))
    genera_html(bandi_approvati)
    print(f"Fatto! Generati {len(bandi_approvati)} bandi in index.html.")
