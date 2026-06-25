"""Sorgente SIOPE: download dei CSV ufficiali da www.siope.it e caricamento.

URL pubblici diretti (nessuna sessione richiesta):
  https://www.siope.it/Siope/documenti/siope2/open/last/SIOPE_ANAGRAFICHE.zip
  https://www.siope.it/Siope/documenti/siope2/open/last/SIOPE_USCITE.{aaaa}.zip
  https://www.siope.it/Siope/documenti/siope2/open/last/SIOPE_ENTRATE.{aaaa}.zip

Struttura confermata:
- ANAG_ENTI_SIOPE: 9 colonne, sottocomparto COMUNE -> 8226 comuni con NUM_ABITANTI
- USCITE/ENTRATE: 5 colonne (COD_ENTE, ANNO, PERIODO, CODICE_GESTIONALE, IMP_*_ATT)
- Importi in centesimi di euro -> dividere per 100
- Codici gestionali ARCONET: formato T.CC.MM.PP.SSS (T=titolo)
"""
from __future__ import annotations
import io
import os
import zipfile
from pathlib import Path
from typing import Optional
import pandas as pd
import requests

from .base import DataSource

BASE_URL = "https://www.siope.it/Siope/documenti/siope2/open/last"
CACHE_DIR = Path(os.environ.get("SIOPE_CACHE", Path.home() / "siope-dashboard" / "cache"))
UA = "Mozilla/5.0 (Hermes-SiopeDashboard)"

# Anni pubblicamente disponibili (2010+ ARCONET dal 2017, formato precedente prima)
DEFAULT_YEARS = list(range(2017, 2027))


def _download(url: str, dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 1000:
        return dest  # cache hit
    r = requests.get(url, headers={"User-Agent": UA}, timeout=120, stream=True)
    r.raise_for_status()
    with open(dest, "wb") as f:
        for chunk in r.iter_content(1 << 16):
            f.write(chunk)
    return dest


def _unzip(zip_path: Path, out_dir: Path) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    files = []
    with zipfile.ZipFile(zip_path) as z:
        for name in z.namelist():
            if not name.endswith(".csv"):
                continue
            target = out_dir / name
            if not target.exists():
                with z.open(name) as src, open(target, "wb") as dst:
                    dst.write(src.read())
            files.append(target)
    return files


def _find_csv(directory: Path, prefix: str) -> Optional[Path]:
    for p in sorted(directory.glob(f"{prefix}*.csv"), reverse=True):
        return p
    return None


class SiopeSource(DataSource):
    name = "siope"

    def __init__(self, cache_dir: Optional[Path] = None, years: Optional[list[int]] = None):
        self.cache_dir = cache_dir or CACHE_DIR
        self.years = years or DEFAULT_YEARS
        self._enti: Optional[pd.DataFrame] = None
        self._codici: Optional[pd.DataFrame] = None
        self._mov_cache: dict[tuple[str, int], pd.DataFrame] = {}

    # --- download ---
    def ensure_anagrafica(self) -> None:
        z = _download(f"{BASE_URL}/SIOPE_ANAGRAFICHE.zip", self.cache_dir / "SIOPE_ANAGRAFICHE.zip")
        _unzip(z, self.cache_dir / "anag")

    def ensure_anno(self, anno: int) -> tuple[Path, Path]:
        """Scarica entrate+uscite di un anno. Ritorna (entrate_csv, uscite_csv)."""
        u = self.cache_dir / f"SIOPE_USCITE.{anno}.zip"
        e = self.cache_dir / f"SIOPE_ENTRATE.{anno}.zip"
        _download(f"{BASE_URL}/SIOPE_USCITE.{anno}.zip", u)
        _download(f"{BASE_URL}/SIOPE_ENTRATE.{anno}.zip", e)
        ud = self.cache_dir / f"usc{anno}"
        ed = self.cache_dir / f"ent{anno}"
        _unzip(u, ud)
        _unzip(e, ed)
        upath = _find_csv(ud, "USCITE") or _find_csv(ud, f"USCITE_{anno}")
        epath = _find_csv(ed, "ENTRATE") or _find_csv(ed, f"ENTRATE_{anno}")
        if not upath or not epath:
            raise RuntimeError(f"CSV non trovati per anno {anno}")
        return epath, upath

    # --- loader ---
    def _load_enti(self) -> pd.DataFrame:
        if self._enti is not None:
            return self._enti
        self.ensure_anagrafica()
        p = _find_csv(self.cache_dir / "anag", "ANAG_ENTI_SIOPE")
        df = pd.read_csv(
            p, header=None,
            names=["cod_ente", "data_inc", "data_esc", "cod_fiscale", "descrizione",
                   "cod_comune", "cod_provincia", "num_abitanti", "sottocomparto"],
            dtype=str,
        )
        df["popolazione"] = pd.to_numeric(
            df["num_abitanti"].replace("N.A.", "0"), errors="coerce"
        ).fillna(0).astype(int)
        # Province/regioni
        rp = _find_csv(self.cache_dir / "anag", "ANAG_REG_PROV")
        if rp:
            reg = pd.read_csv(rp, header=None,
                              names=["ripart_geo", "cod_regione", "regione",
                                     "cod_provincia", "provincia"], dtype=str)
            df = df.merge(reg[["cod_provincia", "regione", "provincia"]],
                          on="cod_provincia", how="left")
        self._enti = df
        return df

    def list_comuni(self) -> pd.DataFrame:
        enti = self._load_enti()
        com = enti[enti["sottocomparto"] == "COMUNE"].copy()
        com = com[com["popolazione"] > 0]
        com = com[["cod_ente", "descrizione", "popolazione", "cod_provincia",
                   "provincia", "regione"]]
        com = com.sort_values(["regione", "provincia", "descrizione"])
        return com.reset_index(drop=True)

    def _load_codici(self) -> pd.DataFrame:
        if self._codici is not None:
            return self._codici
        self.ensure_anagrafica()
        rows = []
        for prefix, tipo in [("ANAG_CODGEST_ENTRATE", "E"), ("ANAG_CODGEST_USCITE", "U")]:
            p = _find_csv(self.cache_dir / "anag", prefix)
            if not p:
                continue
            d = pd.read_csv(p, header=None,
                            names=["codice", "categoria", "descrizione",
                                   "data_inizio", "data_fine"], dtype=str)
            d["tipo"] = tipo
            rows.append(d)
        self._codici = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
        return self._codici

    def get_codici_gestionali(self) -> pd.DataFrame:
        return self._load_codici()

    def get_movimenti(self, cod_ente: str, anni: list[int]) -> pd.DataFrame:
        """Restituisce tutti i movimenti (entrate+uscite) per il comune negli anni."""
        frames = []
        for anno in anni:
            key = (cod_ente, anno)
            if key in self._mov_cache:
                frames.append(self._mov_cache[key])
                continue
            try:
                epath, upath = self.ensure_anno(anno)
            except Exception as ex:
                print(f"[siope] skip anno {anno}: {ex}")
                continue
            # legge solo le righe del comune: pandas filtra dopo read
            for path, tipo, col_imp in [(epath, "E", "imp_entrate"),
                                         (upath, "U", "imp_uscite")]:
                d = pd.read_csv(path, header=None,
                                names=["cod_ente", "anno", "periodo",
                                       "codice_gestionale", col_imp], dtype=str)
                d = d[d["cod_ente"] == cod_ente].copy()
                if d.empty:
                    continue
                d["tipo"] = tipo
                d["importo_eur"] = pd.to_numeric(d[col_imp], errors="coerce") / 100.0
                d = d[["cod_ente", "anno", "periodo", "codice_gestionale",
                       "tipo", "importo_eur"]]
                frames.append(d)
            # cache solo se entrambi caricati (anche vuoti: marco per non ripetere)
            self._mov_cache[key] = pd.concat(
                [f for f in frames if f is not None], ignore_index=True
            ) if frames else pd.DataFrame()
        if not frames:
            return pd.DataFrame(columns=["cod_ente", "anno", "periodo",
                                          "codice_gestionale", "tipo", "importo_eur"])
        return pd.concat(frames, ignore_index=True)