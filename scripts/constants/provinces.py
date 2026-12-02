"""Spanish provinces keyed by INE code, and the DGSFP registry's spellings.

INE codes are the two-digit province codes used by the Instituto Nacional de
Estadística. They match the feature ids in ``es-atlas`` (``provinces``), so a
frontend can join aggregate rows to map geometries directly.

The DGSFP registry spells some provinces in "surname first" form
(``Coruña, A``, ``Palmas (Las)``, ``Rioja (La)``) and others in older or
Spanish-only forms (``Vizcaya``, ``Guipúzcoa``, ``Alava``). Both are mapped
here. Lookups ignore case, accents and surrounding whitespace.
"""

from __future__ import annotations

import unicodedata

# INE code -> canonical province name (official bilingual forms are collapsed to the common one).
INE_PROVINCES: dict[str, str] = {
    "01": "Araba/Álava",
    "02": "Albacete",
    "03": "Alicante/Alacant",
    "04": "Almería",
    "05": "Ávila",
    "06": "Badajoz",
    "07": "Illes Balears",
    "08": "Barcelona",
    "09": "Burgos",
    "10": "Cáceres",
    "11": "Cádiz",
    "12": "Castellón/Castelló",
    "13": "Ciudad Real",
    "14": "Córdoba",
    "15": "A Coruña",
    "16": "Cuenca",
    "17": "Girona",
    "18": "Granada",
    "19": "Guadalajara",
    "20": "Gipuzkoa",
    "21": "Huelva",
    "22": "Huesca",
    "23": "Jaén",
    "24": "León",
    "25": "Lleida",
    "26": "La Rioja",
    "27": "Lugo",
    "28": "Madrid",
    "29": "Málaga",
    "30": "Murcia",
    "31": "Navarra",
    "32": "Ourense",
    "33": "Asturias",
    "34": "Palencia",
    "35": "Las Palmas",
    "36": "Pontevedra",
    "37": "Salamanca",
    "38": "Santa Cruz de Tenerife",
    "39": "Cantabria",
    "40": "Segovia",
    "41": "Sevilla",
    "42": "Soria",
    "43": "Tarragona",
    "44": "Teruel",
    "45": "Toledo",
    "46": "Valencia/València",
    "47": "Valladolid",
    "48": "Bizkaia",
    "49": "Zamora",
    "50": "Zaragoza",
    "51": "Ceuta",
    "52": "Melilla",
}

# Every spelling seen in the registry (or likely to appear) -> INE code.
# Keys are written in natural form; ``normalize_province_name`` is applied to them below.
_PROVINCE_ALIASES: dict[str, str] = {
    # Araba / Álava
    "Alava": "01",
    "Álava": "01",
    "Araba": "01",
    "Araba/Álava": "01",
    "Albacete": "02",
    # Alicante
    "Alicante": "03",
    "Alacant": "03",
    "Alicante/Alacant": "03",
    "Almería": "04",
    "Ávila": "05",
    "Badajoz": "06",
    # Baleares
    "Illes Balears": "07",
    "Islas Baleares": "07",
    "Baleares": "07",
    "Balears (Illes)": "07",
    "Barcelona": "08",
    "Burgos": "09",
    "Cáceres": "10",
    "Cádiz": "11",
    # Castellón
    "Castellón": "12",
    "Castelló": "12",
    "Castellón/Castelló": "12",
    "Ciudad Real": "13",
    "Córdoba": "14",
    # A Coruña
    "Coruña, A": "15",
    "A Coruña": "15",
    "La Coruña": "15",
    "Coruña (A)": "15",
    "Cuenca": "16",
    "Girona": "17",
    "Gerona": "17",
    "Granada": "18",
    "Guadalajara": "19",
    # Gipuzkoa
    "Guipúzcoa": "20",
    "Gipuzkoa": "20",
    "Huelva": "21",
    "Huesca": "22",
    "Jaén": "23",
    "León": "24",
    "Lleida": "25",
    "Lérida": "25",
    # La Rioja
    "Rioja (La)": "26",
    "La Rioja": "26",
    "Rioja": "26",
    "Lugo": "27",
    "Madrid": "28",
    "Málaga": "29",
    "Murcia": "30",
    "Navarra": "31",
    "Navarra (Comunidad Foral de)": "31",
    "Ourense": "32",
    "Orense": "32",
    # Asturias
    "Asturias": "33",
    "Asturias (Principado de)": "33",
    "Palencia": "34",
    # Las Palmas
    "Palmas (Las)": "35",
    "Las Palmas": "35",
    "Pontevedra": "36",
    "Salamanca": "37",
    "Santa Cruz de Tenerife": "38",
    "Cantabria": "39",
    "Segovia": "40",
    "Sevilla": "41",
    "Soria": "42",
    "Tarragona": "43",
    "Teruel": "44",
    "Toledo": "45",
    # Valencia
    "Valencia": "46",
    "València": "46",
    "Valencia/València": "46",
    "Valladolid": "47",
    # Bizkaia
    "Vizcaya": "48",
    "Bizkaia": "48",
    "Zamora": "49",
    "Zaragoza": "50",
    "Ceuta": "51",
    "Melilla": "52",
}


def normalize_province_name(value: str) -> str:
    """Lower-case, strip accents and collapse whitespace for alias lookups."""
    decomposed = unicodedata.normalize("NFKD", value)
    stripped = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(stripped.casefold().split())


PROVINCE_NAME_TO_INE: dict[str, str] = {normalize_province_name(name): code for name, code in _PROVINCE_ALIASES.items()}


def province_to_ine(value: str | None) -> str | None:
    """Return the two-digit INE province code for a registry spelling, or ``None``.

    ``None`` is returned for missing values and for spellings that are not
    in the alias table; callers report the latter so the table can be extended.
    """
    if value is None or not value.strip():
        return None
    return PROVINCE_NAME_TO_INE.get(normalize_province_name(value))
