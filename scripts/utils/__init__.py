"""Utility functions for data extraction and text transformations."""

from __future__ import annotations

from typing import Any

__all__ = [
    "extract_js_data",
    "extract_label_value",
    "text_to_snake_case",
]


def __getattr__(name: str) -> Any:
    # Lazy exports so importing scripts.utils.companies (used by build_db)
    # does not require beautifulsoup4 in the isolated wheel build environment.
    if name in {"extract_js_data", "extract_label_value"}:
        from .data_extraction import extract_js_data, extract_label_value

        return extract_js_data if name == "extract_js_data" else extract_label_value
    if name == "text_to_snake_case":
        from .text_transformations import text_to_snake_case

        return text_to_snake_case
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
