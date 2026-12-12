"""The fictional company's reimbursement limits: one table for the ERP and for the published CSV.

`docs/public/limites-por-cargo-e-cidade.csv` is written from this table (`python -m iakare_expenses_demo limits-csv`),
so the document the agent cites and the limit the ERP enforces cannot drift apart.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

Category = Literal["alimentacao", "hospedagem", "transporte"]
CATEGORIES: tuple[Category, ...] = ("alimentacao", "hospedagem", "transporte")
LABEL: dict[Category, str] = {"alimentacao": "Alimentação", "hospedagem": "Hospedagem", "transporte": "Transporte local"}
UNIT: dict[Category, str] = {"alimentacao": "por dia", "hospedagem": "por noite", "transporte": "por dia"}
ROLES = ("Analista", "Coordenador", "Gerente")
CITIES = ("São Paulo", "Rio de Janeiro", "Brasília", "Recife", "Demais cidades")

# BRL per day or night: (Analista, Coordenador, Gerente)
TABLE: dict[Category, dict[str, tuple[float, float, float]]] = {
    "alimentacao": {
        "São Paulo": (90, 110, 140),
        "Rio de Janeiro": (90, 110, 140),
        "Brasília": (80, 100, 130),
        "Recife": (70, 90, 120),
        "Demais cidades": (60, 80, 100),
    },
    "hospedagem": {
        "São Paulo": (380, 450, 560),
        "Rio de Janeiro": (400, 480, 600),
        "Brasília": (350, 420, 520),
        "Recife": (300, 360, 450),
        "Demais cidades": (250, 300, 380),
    },
    "transporte": {
        "São Paulo": (120, 140, 180),
        "Rio de Janeiro": (120, 140, 180),
        "Brasília": (100, 120, 150),
        "Recife": (90, 110, 140),
        "Demais cidades": (80, 100, 120),
    },
}


def _fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c)).strip()


def table_city(city: str) -> str:
    """The row of the table for a city: one of the listed capitals, or "Demais cidades"."""
    # "São Paulo/SP", "São Paulo - SP" or "São Paulo, SP": the state is not part of the row's name.
    folded = _fold(re.split(r"\s*(?:/|,|\s-\s)\s*", city.strip(), maxsplit=1)[0])
    for name in CITIES[:-1]:
        if _fold(name) == folded:
            return name
    return CITIES[-1]


def limit_for(category: str, city: str, role: str) -> float | None:
    if category not in TABLE or role not in ROLES:
        return None
    return float(TABLE[category][table_city(city)][ROLES.index(role)])


def csv_text() -> str:
    lines = ["categoria,unidade,cidade,cargo,limite_brl"]
    for cat in CATEGORIES:
        for city in CITIES:
            for i, role in enumerate(ROLES):
                lines.append(f"{LABEL[cat]},{UNIT[cat]},{city},{role},{TABLE[cat][city][i]:.2f}")
    return "\n".join(lines) + "\n"
