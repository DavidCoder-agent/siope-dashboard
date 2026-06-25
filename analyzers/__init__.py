"""Analyzer per i 7 indicatori richiesti.

Tutte le analisi operano su un DataFrame long-format proveniente da
DataSource.get_movimenti(cod_ente, anni) e restituiscono dizionari
JSON-serializzabili pronti per l'API.

Codici gestionali ARCONET (formato T.CC.MM.PP.SSS, primo segmento = titolo):
ENTRATE (comuni):
  T1 tributarie, T2 extratributarie (non tributarie), T3 da servizi
  per conto terzi, T5 trasferimenti, T7 entrata da anticipazioni,
  T9 entrate per conto terzi e regolarizzazione.
USCITE (comuni):
  T1 correnti (missioni/programmi), T2 in conto capitale (investimenti),
  T3 rimborsi di prestiti/mutui, T5 uscite per conto terzi/regolarizzazione.
"""
from __future__ import annotations
from collections import defaultdict
from typing import Any
import pandas as pd


def _titolo(codice: str) -> str:
    """Primo segmento del codice gestionale ARCONET ('1.01.02.01.001' -> '1')."""
    if not isinstance(codice, str):
        return ""
    return codice.split(".", 1)[0]


def _aggiungi_titolo(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["titolo"] = df["codice_gestionale"].apply(_titolo)
    return df


# Mappature codici specifici per i controlli richiesti
# (estratte da ANAG_CODGEST_*: prefix del codice -> categoria semantica)
ENTRATA_TRIBUTARIA = "1"
ENTRATA_EXTRATRIBUTARIA = "2"
ENTRATA_INVESTIMENTI = "3"
ENTRATA_TRASFERIMENTI = "5"
ENTRATA_ANTICIPAZIONI = "7"

USCITA_CORRENTE = "1"
USCITA_INVESTIMENTI = "2"  # conto capitale
USCITA_MUTUI = "3"          # rimborsi prestiti

# Sotto-categorie per oneri urbanizzazione / una tantum / utilizzo avanzo:
# Si identificano per sotto-prefix del codice gestionale quando noto.
# Per i comuni ARCONET gli oneri di urbanizzazione sono sotto T1 entrate
# (es. 1.01.01.02.xxx - oneri concessione/urbanizzazione).
# Una tantum = entrate T5 trasferimenti di capitale extraordinary.
# Utilizzo avanzo = identificato dal titolo 7 entrata anticipazioni oppure
# codici specifici 1.05.x: qui usiamo un'euristica conservativa documentata.
ONERI_URBANIZZAZIONE_PREFIX = "1.01.01.02"   # oneri concessione ed urbanizzazione
UNA_TANTUM_PREFIX = "5.02"                    # trasferimenti di capitale una tantum
UTILIZZO_AVANZO_PREFIX = "1.06"               # entrate da avanzi di amministrazione


def _somma_per(df: pd.DataFrame, *col: str) -> pd.DataFrame:
    g = df.groupby(list(col), as_index=False)["importo_eur"].sum()
    return g.sort_values(list(col))


# ---------------------------------------------------------------------------
# 1) Equilibri di bilancio
# ---------------------------------------------------------------------------
def analisi_equilibri(mov: pd.DataFrame) -> dict[str, Any]:
    """Entrate correnti >= Spese correnti + quota mutui.

    Controlla che l'eventuale equilibrio positivo non derivi interamente da:
    - oneri di urbanizzazione (prefix 1.01.01.02)
    - entrate una tantum (T5 capitale)
    - utilizzo avanzo (prefix 1.06)
    """
    m = _aggiungi_titolo(mov)
    out = {"per_anno": []}
    for anno, sub in m.groupby("anno"):
        ent = sub[sub["tipo"] == "E"]
        usc = sub[sub["tipo"] == "U"]
        # Entrate correnti = T1+T2+T3+T5 (correnti) ; escludiamo T9 (regolarizz.)
        entrate_correnti = ent[ent["titolo"].isin(["1", "2", "3", "5"])]["importo_eur"].sum()
        spese_correnti = usc[usc["titolo"] == USCITA_CORRENTE]["importo_eur"].sum()
        quota_mutui = usc[usc["titolo"] == USCITA_MUTUI]["importo_eur"].sum()
        oneri_urb = ent[ent["codice_gestionale"].str.startswith(ONERI_URBANIZZAZIONE_PREFIX)]["importo_eur"].sum()
        una_tantum = ent[ent["codice_gestionale"].str.startswith(UNA_TANTUM_PREFIX)]["importo_eur"].sum()
        utilizzo_avanzo = ent[ent["codice_gestionale"].str.startswith(UTILIZZO_AVANZO_PREFIX)]["importo_eur"].sum()
        surplus = entrate_correnti - (spese_correnti + quota_mutui)
        surplus_al_netto = surplus - (oneri_urb + una_tantum + utilizzo_avanzo)
        out["per_anno"].append({
            "anno": int(anno),
            "entrate_correnti": round(entrate_correnti, 2),
            "spese_correnti": round(spese_correnti, 2),
            "quota_mutui": round(quota_mutui, 2),
            "surplus": round(surplus, 2),
            "oneri_urbanizzazione": round(oneri_urb, 2),
            "entrate_una_tantum": round(una_tantum, 2),
            "utilizzo_avanzo": round(utilizzo_avanzo, 2),
            "surplus_al_netto_componenti": round(surplus_al_netto, 2),
            "equilibrio_formale": bool(surplus >= 0),
            "equilibrio_strutturale": bool(surplus_al_netto >= 0),
            "dipendenza_componenti_non_strutturali": bool(
                surplus >= 0 and surplus_al_netto < 0
            ),
        })
    out["per_anno"].sort(key=lambda r: r["anno"])
    return out


# ---------------------------------------------------------------------------
# 2) Avanzo di amministrazione (approssimazione SIOPE)
# ---------------------------------------------------------------------------
def analisi_avanzo(mov: pd.DataFrame) -> dict[str, Any]:
    """SIOPE non ha lo stato patrimoniale. Approssimazione:
    Cassa netta = entrate correnti - spese correnti - quota mutui.
    Scomposizione per destinazione (codici gestionali specifici):
    - accantonata: codici di accantonamento (T9 uscite/regolarizzazioni)
    - vincolata: entrate vincolate (T3 entrate da servizi per conto terzi +
      trasferimenti destinazione specifica T5 con vincolo)
    - destinata investimenti: uscite T2 + entrate T3 in conto capitale
    - libera: residuo
    """
    m = _aggiungi_titolo(mov)
    out = {"per_anno": []}
    for anno, sub in m.groupby("anno"):
        ent = sub[sub["tipo"] == "E"]
        usc = sub[sub["tipo"] == "U"]
        entrate_correnti = ent[ent["titolo"].isin(["1", "2", "3", "5"])]["importo_eur"].sum()
        spese_correnti = usc[usc["titolo"] == USCITA_CORRENTE]["importo_eur"].sum()
        quota_mutui = usc[usc["titolo"] == USCITA_MUTUI]["importo_eur"].sum()
        cassa_netta = entrate_correnti - spese_correnti - quota_mutui
        # componenti
        accantonata = usc[usc["titolo"] == "9"]["importo_eur"].sum()  # regolarizzazioni/accantonamenti
        vincolata = ent[ent["titolo"].isin(["3"])]["importo_eur"].sum()
        destinata_investimenti = usc[usc["titolo"] == USCITA_INVESTIMENTI]["importo_eur"].sum()
        libera = cassa_netta - (accantonata + vincolata + destinata_investimenti)
        out["per_anno"].append({
            "anno": int(anno),
            "cassa_netta_approssimata": round(cassa_netta, 2),
            "quota_accantonata": round(accantonata, 2),
            "quota_vincolata": round(vincolata, 2),
            "quota_destinata_investimenti": round(destinata_investimenti, 2),
            "quota_libera": round(libera, 2),
            "nota": "Stima su base cassa SIOPE. Per l'avanzo formale serve il consuntivo (OpenBDP).",
        })
    out["per_anno"].sort(key=lambda r: r["anno"])
    return out


# ---------------------------------------------------------------------------
# 3) Analisi delle entrate
# ---------------------------------------------------------------------------
TITOLI_ENTRATE_LABEL = {
    "1": "Tributarie",
    "2": "Extratributarie",
    "3": "Servizi per conto terzi",
    "5": "Trasferimenti",
    "7": "Anticipazioni",
    "9": "Regolarizzazione",
}

TITOLI_USCITE_LABEL = {
    "1": "Spese correnti",
    "2": "Investimenti (conto capitale)",
    "3": "Rimborsi mutui",
    "5": "Conto terzi / regolarizzazione",
    "9": "Regolarizzazione",
}


def analisi_entrate(mov: pd.DataFrame) -> dict[str, Any]:
    m = _aggiungi_titolo(mov)
    ent = m[m["tipo"] == "E"]
    per_anno = []
    serie = defaultdict(dict)
    for anno, sub in ent.groupby("anno"):
        per_titolo = sub.groupby("titolo")["importo_eur"].sum().to_dict()
        row = {"anno": int(anno)}
        totale = 0.0
        for t, label in TITOLI_ENTRATE_LABEL.items():
            v = float(per_titolo.get(t, 0.0))
            row[label] = round(v, 2)
            serie[label][int(anno)] = round(v, 2)
            totale += v
        row["Totale entrate"] = round(totale, 2)
        per_anno.append(row)
    per_anno.sort(key=lambda r: r["anno"])
    return {
        "per_anno": per_anno,
        "serie_storica": dict(serie),
        "titoli_descrizione": TITOLI_ENTRATE_LABEL,
    }


# ---------------------------------------------------------------------------
# 4) Spesa corrente per missione e per dipendenti
# ---------------------------------------------------------------------------
# Codici gestionali ARCONET per i comuni: i primi 3 segmenti = missione.
# Non esiste un prefix univoco per la spesa di personale: si identificano
# i codici tramite la descrizione dell'anagrafica codici gestionali
# (parole: personale, stipendi, ritenute, trattamento, retribuzione).
MISSIONE_PREFIX_DEPTH = 3  # 1.MM.xx.xx.xxx -> missione = primi 3 segmenti
DIPENDENTI_KEYWORDS = ("PERSONALE", "STIPEND", "RETRIBUZ", "RITENUT",
                       "TRATTAMENTO", "COMPARTO", "TFR", "T.F.R.")


def _missione(codice: str) -> str:
    if not isinstance(codice, str):
        return ""
    parts = codice.split(".")
    if len(parts) >= 3:
        return ".".join(parts[:3])
    return codice


def _codici_dipendenti(codici: pd.DataFrame | None) -> set[str]:
    """Set di codici gestionali uscita che riguardano il personale."""
    if codici is None or codici.empty:
        return set()
    u = codici[codici["tipo"] == "U"]
    mask = u["descrizione"].str.upper().apply(
        lambda s: any(k in str(s) for k in DIPENDENTI_KEYWORDS)
    )
    return set(u[mask]["codice"])


def analisi_spesa_corrente(mov: pd.DataFrame,
                           codici: pd.DataFrame | None = None) -> dict[str, Any]:
    m = _aggiungi_titolo(mov)
    usc = m[(m["tipo"] == "U") & (m["titolo"] == USCITA_CORRENTE)].copy()
    usc["missione"] = usc["codice_gestionale"].apply(_missione)
    # Per missione (serie storica)
    ser_m = usc.groupby(["anno", "missione"])["importo_eur"].sum().unstack(fill_value=0.0)
    serie_missione = {col: {int(y): float(v) for y, v in ser_m[col].items()}
                      for col in ser_m.columns}
    # Per dipendenti: identifica i codici dall'anagrafica descrizione
    cod_dip = _codici_dipendenti(codici)
    dip = usc[usc["codice_gestionale"].isin(cod_dip)]
    ser_dip = dip.groupby("anno")["importo_eur"].sum()
    serie_dipendenti = {int(y): float(v) for y, v in ser_dip.items()}
    # Totale per anno
    totale_anno = {int(y): float(v) for y, v in usc.groupby("anno")["importo_eur"].sum().items()}
    return {
        "serie_per_missione": serie_missione,
        "serie_dipendenti": serie_dipendenti,
        "serie_totale_spesa_corrente": totale_anno,
        "n_codici_dipendenti": len(cod_dip),
        "note": "Missione = primi 3 segmenti del codice gestionale (1.MM.xx.xx.xxx). "
                "Dipendenti = codici la cui descrizione in anagrafica contiene "
                "personale/stipendi/retribuzioni/ritenute/trattamento/comparto/TFR.",
    }


# ---------------------------------------------------------------------------
# 5) Investimenti: spesa pro capite, in conto capitale vs stanziamenti
# ---------------------------------------------------------------------------
def analisi_investimenti(mov: pd.DataFrame, popolazione: int) -> dict[str, Any]:
    m = _aggiungi_titolo(mov)
    inv = m[(m["tipo"] == "U") & (m["titolo"] == USCITA_INVESTIMENTI)]
    serie = {}
    dettaglio = []
    for anno, sub in inv.groupby("anno"):
        totale = float(sub["importo_eur"].sum())
        pro_capite = totale / popolazione if popolazione else 0.0
        # Scomposizione: investimenti nuovi (T2) vs reinvestimenti
        # ARCONET non separa esplicitamente "stanziamenti" (che sono competenza,
        # non cassa). SIOPE è cassa: distinguiamo tra spesa diretta e
        # trasferimenti in conto capitale.
        diretta = float(sub[~sub["codice_gestionale"].str.startswith("2.06")]["importo_eur"].sum())
        trasferim = float(sub[sub["codice_gestionale"].str.startswith("2.06")]["importo_eur"].sum())
        serie[int(anno)] = {
            "totale": round(totale, 2),
            "pro_capite": round(pro_capite, 2),
            "spesa_diretta": round(diretta, 2),
            "trasferimenti_capitale": round(trasferim, 2),
        }
        dettaglio.append({"anno": int(anno), **serie[int(anno)]})
    dettaglio.sort(key=lambda r: r["anno"])
    return {
        "serie": serie,
        "per_anno": dettaglio,
        "popolazione": popolazione,
        "note": "SIOPE = cassa: 'stanziamenti' non sono tracciati. "
                "Distinzione: spesa diretta vs trasferimenti in c/capitale.",
    }


# ---------------------------------------------------------------------------
# 6) Cassa / debiti residui
# ---------------------------------------------------------------------------
def analisi_cassa_debiti(mov: pd.DataFrame) -> dict[str, Any]:
    """Cassa: entrate - uscite cumulata annualmente.
    Debiti residui: SIOPE non ha i debiti fuori cassa. Proxy =
    rimborsi mutui futuri stimati (T3 uscite) e cassa cumulata.
    """
    m = _aggiungi_titolo(mov)
    per_anno = []
    cumul = 0.0
    for anno, sub in m.groupby("anno"):
        ent = sub[sub["tipo"] == "E"]["importo_eur"].sum()
        usc = sub[sub["tipo"] == "U"]["importo_eur"].sum()
        mutui_anno = sub[(sub["tipo"] == "U") & (sub["titolo"] == USCITA_MUTUI)]["importo_eur"].sum()
        cassa_periodo = ent - usc
        cumul += cassa_periodo
        per_anno.append({
            "anno": int(anno),
            "entrate": round(ent, 2),
            "uscite": round(usc, 2),
            "cassa_periodo": round(cassa_periodo, 2),
            "cassa_cumulata": round(cumul, 2),
            "rimborsi_mutui_anno": round(mutui_anno, 2),
            "rapporto_cassa_mutui": round(cumul / mutui_anno, 2) if mutui_anno else None,
        })
    per_anno.sort(key=lambda r: r["anno"])
    return {
        "per_anno": per_anno,
        "note": "Debiti residui formali non disponibili in SIOPE. "
                "Proxy: rimborsi mutui annuali (T3) + rapporto cassa/rimborsi.",
    }


# ---------------------------------------------------------------------------
# 7) Partecipate
# ---------------------------------------------------------------------------
# Trasferimenti di capitale a società partecipate: codici T2.06.x con
# destinazione "societa' partecipate". ARCONET non ha un prefisso univoco:
# usiamo i codici che nel campo descrizione (anagrafica) contengono
# "partecipat" o "societa'".
PARTICIPATE_KEYWORDS = ("PARTICIPAT", "SOCIETA'", "SOCIETA", "AZIENDA SPECIALE",
                        "CONSORTILE", "IN HOUSE")


def analisi_partecipate(mov: pd.DataFrame, codici: pd.DataFrame) -> dict[str, Any]:
    """Trasferimenti a società partecipate: individua codici gestionali U
    la cui descrizione contiene parole-chiave (partecipat/societa'/...).
    """
    if codici is None or codici.empty:
        return {"per_anno": [], "serie": {}, "note": "Anagrafica codici non disponibile."}
    ucod = codici[codici["tipo"] == "U"].copy()
    mask = ucod["descrizione"].str.upper().apply(
        lambda s: any(k in str(s) for k in PARTICIPATE_KEYWORDS)
    )
    cod_part = set(ucod[mask]["codice"])
    m = mov[mov["codice_gestionale"].isin(cod_part)]
    serie = {}
    dettaglio = []
    for anno, sub in m.groupby("anno"):
        totale = float(sub["importo_eur"].sum())
        serie[int(anno)] = round(totale, 2)
        dettaglio.append({"anno": int(anno), "totale": round(totale, 2),
                          "n_codici_distinti": int(sub["codice_gestionale"].nunique())})
    dettaglio.sort(key=lambda r: r["anno"])
    # Dettaglio codici usati
    codici_usati = sorted(cod_part & set(mov["codice_gestionale"].unique()))
    return {
        "serie": serie,
        "per_anno": dettaglio,
        "codici_identificati": list(codici_usati)[:50],
        "n_codici_totali": len(cod_part),
        "note": "Identificazione euristica per descrizione codice gestionale "
                "(parole: partecipat/societa'/azienda speciale/consortile/in house).",
    }


# ---------------------------------------------------------------------------
# Orchestrazione
# ---------------------------------------------------------------------------
def run_all(mov: pd.DataFrame, popolazione: int, codici: pd.DataFrame | None = None) -> dict[str, Any]:
    return {
        "equilibri": analisi_equilibri(mov),
        "avanzo": analisi_avanzo(mov),
        "entrate": analisi_entrate(mov),
        "spesa_corrente": analisi_spesa_corrente(mov, codici if codici is not None else None),
        "investimenti": analisi_investimenti(mov, popolazione),
        "cassa_debiti": analisi_cassa_debiti(mov),
        "partecipate": analisi_partecipate(mov, codici if codici is not None else pd.DataFrame()),
    }