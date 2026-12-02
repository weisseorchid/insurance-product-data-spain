"""DGSFP mediator classes grouped by the kind of person they identify."""

from __future__ import annotations

from typing import Literal

PersonType = Literal["natural", "legal", "unknown"]

# DGSFP mediator classes that identify a legal person (persona jurídica).
# Unlisted or empty values are treated as unknown and excluded from legal-only.
LEGAL_MEDIATOR_CLASSES = frozenset(
    {
        "Agente exclusivo PJ",
        "Corredor de Seguros PJ",
        "Agente de seguros vinculado Persona Juridica",
        "Corredor de Reaseguros RJ",
        "Operador de banca-seguros Vinculados",
        "Agente exclusivo OBS",
    }
)

NATURAL_MEDIATOR_CLASSES = frozenset(
    {
        "Agente exclusivo PF",
        "Corredor de Seguros PF",
        "Agente de seguros vinculado Persona Física",
    }
)


def person_type_for_class(mediator_class: str | None) -> PersonType:
    """Classify a mediator class as ``natural``, ``legal`` or ``unknown``."""
    if mediator_class in NATURAL_MEDIATOR_CLASSES:
        return "natural"
    if mediator_class in LEGAL_MEDIATOR_CLASSES:
        return "legal"
    return "unknown"
