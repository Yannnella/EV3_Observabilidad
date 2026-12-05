import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _disyuntor_cerrado():
    """EP3: el disyuntor del LLM es global; cada prueba parte con el LLM disponible."""
    from src.llm import DISYUNTOR
    DISYUNTOR.reiniciar()
    yield
    DISYUNTOR.reiniciar()
