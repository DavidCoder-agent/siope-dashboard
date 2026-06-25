"""Interfaccia astratta per le sorgenti dati comunali.

SIOPE è la prima implementazione; OpenBDP/ReNDiS può essere aggiunta
come seconda implementazione senza modificare gli analyzer o la UI.
"""
from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional
import pandas as pd


@dataclass
class ComuneInfo:
    cod_ente: str
    descrizione: str
    popolazione: int
    provincia: str
    regione: Optional[str] = None


class DataSource(ABC):
    """Contratto minimo: lista comuni + movimenti per ente/anno."""

    name: str = "base"

    @abstractmethod
    def list_comuni(self) -> pd.DataFrame:
        """DataFrame con almeno: cod_ente, descrizione, popolazione, provincia."""

    @abstractmethod
    def get_movimenti(self, cod_ente: str, anni: list[int]) -> pd.DataFrame:
        """Movimenti (entrate/uscite) long-format con colonne:
        cod_ente, anno, periodo, codice_gestionale, tipo (E/U), importo_eur.
        """

    @abstractmethod
    def get_codici_gestionali(self) -> pd.DataFrame:
        """Anagrafica codici gestionali: codice, tipo (E/U), descrizione, validita.
        Permette agli analyzer di risolvere le etichette umane.
        """