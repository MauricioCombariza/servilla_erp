"""Los scripts de backend/scripts no los importa ninguna prueba: al menos que compilen.
(El 2026-12-04 un error de sangría en comparar_buscar.py pasó la CI y falló en producción.)"""
import py_compile
from pathlib import Path

import pytest

SCRIPTS = sorted((Path(__file__).resolve().parent.parent / "scripts").glob("*.py"))


@pytest.mark.parametrize("ruta", SCRIPTS, ids=lambda p: p.name)
def test_script_compila(ruta):
    py_compile.compile(str(ruta), doraise=True)
