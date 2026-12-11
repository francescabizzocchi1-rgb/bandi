import os
import json
import requests
from datetime import datetime
from google import genai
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
# 2. SCARICAMENTO BANDI DA inPA
# ==========================================
def scarica_bandi_inpa():
    url = "https://portale.inpa.gov.it/concorsi-smart/api/out/search/public"
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0"
    }
    # Scarica gli ultimi 150 bandi aperti ordinati per data di pubblicazione
    payload = {
        "text": "",
        "page": 0,
        "size": 150,
        "sort": "dataPubblicazione,DESC",
        "status": ["OPEN"]
    }
    response = requests.post(url, json=payload, headers=headers, timeout=30)
    response.raise_for_status()
    return response.json().get("content", [])

# ==========================================
# 3. FILTRO INTELLIGENTE CON AI
# ==========================================
class ValutazioneBando(BaseModel):
    idoneo: bool
    motivo_breve: str
    titolo_pulito: str

def valuta_con_ai(client, bando):
    titolo = bando.get("titolo", "")
    descrizione = bando.get("descrizione", "")
    requisiti = bando.get("requisiti", "")
    
    prompt = f"""
    Analizza questo bando pubblico e determina se una candidata con questo profilo può partecipare:
    PROFILO CANDIDATA: {LAUREA_TARGET}
    AMBITI DI INTERESSE PRIORITARI: Biologia molecolare, genomica, oncologia, anatomia patologica, diagnostica molecolare, ricerca biomedica, laboratorio analisi, biobanche, istruzione/ricerca scientifica.
    
    DATI DEL BANDO:
    - Titolo: {titolo}
    - Descrizione: {descrizione[:1500]}
    - Requisiti: {requisiti[:1500]}
    
    Regole di selezione:
    - Rispondi idoneo=true se il bando richiede la laurea LM-6 (Biologia), una laurea equipollente/affine (es. Biotecnologie LM-9), una laurea triennale in Biologia (L-13) o Scienze Biologiche, oppure se è aperto a qualsiasi laurea (es. profili amministrativi/gestionali generici) o richiede solo diploma/licenza media.
    - Rispondi idoneo=true anche per borse di studio, assegni di ricerca o incarichi in ambito oncologico, genomico, biomolecolare o di patologia molecolare accessibili ai biologi.
    - Rispondi idoneo=false se richiede chiaramente una laurea diversa ed esclusiva (es. Medicina e Chirurgia, Infermieristica, Farmacia, Ingegneria, Giurisprudenza, Economia) oppure l'iscrizione a un albo professionale diverso da quello dei Biologi.
    - Nota bene: molti bandi sanitari richiedono la specializzazione post-laurea (es. Patologia Clinica e Biochimica Clinica, Genetica Medica) o l'iscrizione all'Ordine dei Biologi: se il bando richiede espressamente la Scuola di Specializzazione, segnalalo in 'motivo_breve' ma metti comunque idoneo=true così la candidata può valutarlo.
    - In 'motivo_breve' scrivi max 12 parole sul requisito richiesto (es. "Richiesta LM-6/equipollenti + abilitazione Biologi" oppure "Borsa ricerca oncologia - LM-6").
    - In 'titolo_pulito' riassumi l'oggetto del concorso in modo chiaro (max 15 parole).
    """
    
    try:
        response = client.models.generate_content(
            model="gemini-2.5-flash",
            contents=prompt,
            config={
                "response_mime_type": "application/json",
                "response_schema": ValutazioneBando,
                "temperature": 0.1,
            },
        )
        return json.loads(response.text)
    except Exception as e:
        print(f"Errore AI su bando {bando.get('id')}: {e}")
        return {"idoneo": True, "motivo_breve": "Da verificare manualmente", "titolo_pulito": titolo[:80]}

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
                <div class="requisito">🧬 {b['motivo']}</div>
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
        <h1>🧬 Bandi inPA — Biologia & Ricerca (Nord e Centro Italia)</h1>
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
    bandi_grezzi = scarica_bandi_inpa()
    bandi_approvati = []

    for b in bandi_grezzi:
        # 1. Filtro geografico
        regioni_bando = [r.get("descrizione", "") for r in b.get("regioni", [])]
        if not any(reg.lower() in [rb.lower() for rb in regioni_bando] for reg in REGIONI_TARGET):
            continue

        # 2. Filtro AI sulla classe di laurea e ambito
        valutazione = valuta_con_ai(client, b)
        if valutazione.get("idoneo"):
            scadenza_raw = b.get("dataScadenza", "")
            scadenza_fmt = scadenza_raw[:10] if scadenza_raw else "N/D"
            
            bandi_approvati.append({
                "ente": b.get("enteRiferimento", {}).get("denominazione", "Ente Pubblico"),
                "regione": ", ".join(regioni_bando),
                "titolo": valutazione.get("titolo_pulito", b.get("titolo")),
                "motivo": valutazione.get("motivo_breve", ""),
                "scadenza": scadenza_fmt,
                "link": f"https://www.inpa.gov.it/bandi-e-avvisi/dettaglio-bando-avviso/?concorso_id={b.get('id')}"
            })

    # Ordina per scadenza più vicina
    bandi_approvati.sort(key=lambda x: x["scadenza"])
    genera_html(bandi_approvati)
    print(f"Fatto! Generati {len(bandi_approvati)} bandi in index.html.")
