from typing import Any

from pydantic import BaseModel, Field


class PorNumeroRequest(BaseModel):
    # Órdenes separadas por comas, espacios o saltos de línea (se pega desde Excel)
    ordenes: str = Field(min_length=1, max_length=50_000)


class ConsultaOrdenesResultado(BaseModel):
    total: int
    columnas: list[str]
    filas: list[dict[str, Any]]  # vista previa: las primeras VISTA_PREVIA
