import sys
from typing import Any


def _build_logger() -> Any:
    try:
        from loguru import logger as loguru_logger
    except ImportError:
        import logging

        logging.basicConfig(
            stream=sys.stderr,
            level=logging.INFO,
            format="%(asctime)s | %(levelname)s | %(name)s:%(funcName)s:%(lineno)d - %(message)s",
        )
        return logging.getLogger("insurance_product_data_sp")

    # Remove default logger to avoid duplicate logging
    loguru_logger.remove()
    loguru_logger.add(
        sys.stderr,
        level="INFO",
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | "
        "<level>{level}</level> | "
        "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - "
        "<level>{message}</level>",
    )
    return loguru_logger


logger = _build_logger()
