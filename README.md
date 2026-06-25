# SIOPE Dashboard

Dashboard per l'analisi di bilancio dei comuni italiani su dati di cassa SIOPE
(Banca d'Italia · Ragioneria Generale dello Stato). Risolve il problema dell'UX
del sito https://www.siope.it/Siope/ esponendo in un'unica pagina le 7 analisi
fondamentali per il comune selezionato.

## Stack
- **Backend**: Python 3.13 + FastAPI + uvicorn
- **Data**: pandas, CSV SIOPE (cache su disco, download incrementale)
- **Frontend**: HTML + Tailwind CSS (CDN) + Chart.js (CDN) — zero build step
- **Architettura**: sorgenti dati pluggabili (`sources/` con `DataSource` astratta).
  SIOPE è la prima implementazione; OpenBDP/ReNDiS può essere aggiunto come modulo.

## Avvio
```bash
pip install -r requirements.txt
python3 main.py          # http://localhost:8000
# oppure:
PORT=8080 python3 main.py
```

Al primo avvio per ogni anno richiesto viene scaricato lo zip SIOPE
(~40MB entrate, ~75MB uscite per anno) e messo in cache in `cache/`.
I download successivi usano la cache.

## Endpoint API
| Metodo | Path | Descrizione |
|--------|------|-------------|
| GET | `/` | Dashboard HTML |
| GET | `/api/health` | Stato |
| GET | `/api/anni` | Anni disponibili |
| GET | `/api/comuni?q=...&limit=N` | Autocomplete comuni |
| GET | `/api/comune/{cod_ente}` | Info comune |
| GET | `/api/analisi/{cod_ente}?anni=2023,2024` | Tutte e 7 le analisi |

## Le 7 analisi
1. **Equilibri di bilancio** — entrate correnti ≥ spese correnti + quota mutui,
   con controllo che l'equilibrio non derivi da oneri di urbanizzazione,
   entrate una tantum, utilizzo avanzo.
2. **Avanzo di amministrazione** — scomposizione in accantonata / vincolata /
   destinata agli investimenti / libera (approssimazione su base cassa).
3. **Entrate** — tributarie / extratributarie / servizi per conto terzi /
   trasferimenti / regolarizzazioni, per titolo e serie storica.
4. **Spesa corrente** — serie storica per missione (codice gestionale
   `1.MM.xx.xx.xxx`) e per dipendenti (`1.12.*`).
5. **Investimenti** — spesa totale e pro capite, diretta vs trasferimenti
   in conto capitale.
6. **Cassa & debiti residui** — cassa cumulata, rimborsi mutui, rapporto
   cassa/rimborsi (proxy dei debiti residui).
7. **Partecipate** — trasferimenti a società partecipate identificati
   euristicamente per descrizione del codice gestionale
   (partecipat / societa' / azienda speciale / consortile / in house).

## Limiti noti (SIOPE è un sistema di cassa)
- **Avanzo di amministrazione formale**: richiede lo stato patrimoniale →
  integrare OpenBDP/ReNDiS.
- **Debiti residui completi**: SIOPE non traccia i debiti fuori cassa.
- **Inventario delle partecipate**: SIOPE mostra solo i trasferimenti,
  non la lista delle società. Per l'inventario serve il bilancio consuntivo.
- **Stanziamenti vs cassa**: SIOPE = cassa; gli stanziamenti sono competenza
  e non sono tracciati.

L'architettura `DataSource` permette di aggiungere queste fonti in futuro
senza modificare gli analyzer o la UI.

## Struttura
```
siope-dashboard/
├── main.py                # server FastAPI
├── requirements.txt
├── sources/
│   ├── base.py            # DataSource astratta
│   ├── siope.py           # implementazione SIOPE
│   └── __init__.py
├── analyzers/
│   └── __init__.py        # 7 funzioni di analisi
├── static/
│   └── index.html         # dashboard single-page
└── cache/                 # CSV scaricati (gitignore)
```

## Licenza dati
SIOPE: Creative Commons Attribuzione - Non commerciale 4.0 Internazionale (CC BY-NC 4.0).