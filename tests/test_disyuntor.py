"""Corrección EP3: disyuntor (circuit breaker) del LLM remoto.

Hallazgo en los registros: con GitHub Models retirado, cada llamada al LLM falla y el agente lo vuelve a
intentar en cada consulta. El disyuntor hace que, tras un fallo, el agente deje de llamar al LLM durante
un tiempo y use directamente su respaldo local."""
import time
from datetime import date

from src.agente import AgenteDuoc
from src.llm import CONTADOR, DISYUNTOR, DisyuntorLLM
from src.memoria import MemoriaAgente
from tests.simulados import RagSimulado

NOV = date(2026, 11, 10)
PRACTICA = "Soy de Contabilidad General, llevo 72% de la malla y quiero empezar mi práctica"


def test_se_abre_tras_un_fallo_y_se_cierra_al_terminar_el_enfriamiento():
    d = DisyuntorLLM(activo=True, enfriamiento=300)
    assert d.disponible()
    d.registrar_fallo(ValueError("got str: 'OK'"))
    assert not d.disponible() and d.fallos == 1 and "OK" in d.ultimo_error
    d.abierto_hasta = time.time() - 1          # simula que pasaron los 300 s
    assert d.disponible()


def test_un_exito_cierra_el_disyuntor():
    d = DisyuntorLLM(activo=True, enfriamiento=300)
    d.registrar_fallo("error")
    d.registrar_exito()
    assert d.disponible()


def test_desactivado_no_bloquea_nunca():
    d = DisyuntorLLM(activo=False)
    d.registrar_fallo("error")
    assert d.disponible() and d.fallos == 1


def _agente_con_llm_caido(tmp_path, llamadas: list):
    def planificador_caido(consulta, contexto):
        llamadas.append(consulta)
        raise ValueError("Unexpected response type from OpenAI-compatible endpoint, got str: 'OK'")

    agente = AgenteDuoc(rag=RagSimulado(), memoria=MemoriaAgente(":memory:"), salidas=tmp_path, registrar=False)
    agente.planificador_llm = planificador_caido
    return agente


def test_con_el_llm_caido_solo_se_llama_una_vez(tmp_path):
    llamadas = []
    agente = _agente_con_llm_caido(tmp_path, llamadas)
    respuestas = [agente.conversar(PRACTICA, f"estudiante{i}", "s1", NOV) for i in range(3)]
    assert len(llamadas) == 1                   # sin disyuntor serían 3 llamadas fallidas
    assert all(r.metodo_plan.startswith("reglas") for r in respuestas)
    assert all(r.tramites[0]["etapa"] == "reunir_documentos" for r in respuestas)  # el servicio no se degrada
    assert respuestas[0].llm_fallbacks == 1 and not respuestas[0].llm_disponible
    assert "disyuntor abierto" in " ".join(t["texto"] for t in respuestas[1].traza)


def test_sin_disyuntor_se_insiste_en_cada_consulta(tmp_path, monkeypatch):
    monkeypatch.setattr(DISYUNTOR, "activo", False)   # comportamiento anterior a la corrección
    llamadas = []
    agente = _agente_con_llm_caido(tmp_path, llamadas)
    for i in range(3):
        agente.conversar(PRACTICA, f"estudiante{i}", "s1", NOV)
    assert len(llamadas) == 3


def test_el_contador_registra_los_respaldos(tmp_path):
    fallbacks0 = CONTADOR.fallbacks
    agente = _agente_con_llm_caido(tmp_path, [])
    agente.conversar(PRACTICA, "ana", "s1", NOV)
    assert CONTADOR.fallbacks - fallbacks0 == 1
