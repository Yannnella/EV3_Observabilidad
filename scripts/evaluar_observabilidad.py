"""Evaluación de observabilidad (EP3, IE1–IE3): precisión, consistencia, errores, latencia y recursos.

Ejecuta:
  1) Los 15 escenarios funcionales multi-turno (evaluacion/escenarios_agente.json).
  2) La batería de variabilidad de datos y resiliencia (evaluacion/escenarios_variabilidad.json),
     repitiendo cada variante para medir consistencia y estabilidad de respuesta.
  3) El análisis automático de logs y anomalías sobre los eventos generados en logs/agente.jsonl.

Uso:
  python scripts/evaluar_observabilidad.py                # modo local con ChromaDB real (sin LLM remoto)
  python scripts/evaluar_observabilidad.py --simulado     # modo simulado ultrarrápido (sin red ni embeddings)
  python scripts/evaluar_observabilidad.py --repeticiones 3 --limpiar-logs

Medición de la corrección EP3 (disyuntor del LLM), con un LLM caído inyectado como el de GitHub Models:
  python scripts/evaluar_observabilidad.py --falla-llm --sin-disyuntor   # ANTES de la corrección
  python scripts/evaluar_observabilidad.py --falla-llm                   # DESPUÉS de la corrección
  python scripts/evaluar_observabilidad.py --limpiar-logs                 # corrida normal (deja los logs del dashboard limpios)
"""
import argparse
import json
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# EP3 · disyuntor del LLM: la configuración se lee al importar src, así que --sin-disyuntor se aplica antes
if "--sin-disyuntor" in sys.argv:
    import os
    os.environ["LLM_DISYUNTOR"] = "0"

from scripts.evaluar_agente import verificar  # noqa: E402
from src.agente import AgenteDuoc, crear_agente  # noqa: E402
from src.config import AGENTE_LOG_PATH, SPANS_LOG_PATH  # noqa: E402
from src.guardrails import normalizar  # noqa: E402
from src.llm import CONTADOR, DISYUNTOR  # noqa: E402
from src.memoria import MemoriaAgente  # noqa: E402
from src.observabilidad import analizar_observabilidad, cargar_jsonl  # noqa: E402
from tests.simulados import RagSimulado  # noqa: E402


def _jaccard_palabras(a: str, b: str) -> float:
    pa = set(normalizar(a).split())
    pb = set(normalizar(b).split())
    if not pa and not pb:
        return 1.0
    if not pa or not pb:
        return 0.0
    return len(pa & pb) / len(pa | pb)


# EP3 · disyuntor del LLM: inyección de un LLM caído (se activa con --falla-llm)
INYECCION_LLM = {"activa": False, "demora_ms": 400}


def planificador_caido(demora_ms: int):
    """Imita al proveedor retirado: cada llamada tarda `demora_ms` y termina en el mismo error que GitHub Models."""
    def planificar_llm(consulta, contexto):
        CONTADOR.llamadas += 1
        time.sleep(demora_ms / 1000)
        CONTADOR.errores += 1
        raise ValueError("Unexpected response type from OpenAI-compatible endpoint. Expected a dict or "
                         "openai.BaseModel, got str: 'OK\\r\\n'")
    return planificar_llm


def _crear_agente(simulado: bool, salidas: Path, registrar: bool = True, falla_rag: int = 0):
    if simulado or falla_rag > 0:
        agente = AgenteDuoc(
            rag=RagSimulado(falla=falla_rag),
            memoria=MemoriaAgente(":memory:"),
            salidas=salidas,
            registrar=registrar,
        )
    else:
        agente = crear_agente(memoria_db=":memory:", dir_vectorial=None, salidas=salidas, registrar=registrar)
    if INYECCION_LLM["activa"]:
        agente.planificador_llm = planificador_caido(INYECCION_LLM["demora_ms"])
    return agente


def evaluar_funcionales(agente, escenarios: list) -> dict:
    total_turnos, turnos_ok, escenarios_ok = 0, 0, 0
    criterios_hits, criterios_tot = {}, {}
    resultados = []
    for esc in escenarios:
        usuario = f"obs_{esc['id']}"
        ok_esc = True
        for t in esc["turnos"]:
            r = agente.conversar(t["mensaje"], usuario, f"{esc['id']}-{t['sesion']}", date.fromisoformat(esc["fecha"]))
            checks = verificar(t["esperado"], r, agente, usuario)
            total_turnos += 1
            if all(checks.values()):
                turnos_ok += 1
            else:
                ok_esc = False
            for k, v in checks.items():
                criterios_tot[k] = criterios_tot.get(k, 0) + 1
                criterios_hits[k] = criterios_hits.get(k, 0) + int(bool(v))
        if ok_esc:
            escenarios_ok += 1
        resultados.append({"id": esc["id"], "nombre": esc["nombre"], "ok": ok_esc})

    precision_turnos = round((turnos_ok / total_turnos) * 100.0, 2) if total_turnos else 0.0
    return {
        "escenarios": len(escenarios),
        "escenarios_ok": escenarios_ok,
        "turnos": total_turnos,
        "turnos_ok": turnos_ok,
        "precision_turnos_pct": precision_turnos,
        "por_criterio": {k: f"{criterios_hits[k]}/{criterios_tot[k]}" for k in sorted(criterios_tot)},
        "detalle": resultados,
    }


def evaluar_variabilidad(simulado: bool, salidas: Path, escenarios_var: list, repeticiones: int) -> dict:
    grupos = []
    corridas_totales, corridas_ok = 0, 0
    consistencias_estrategia, consistencias_similitud = [], []
    agente_base = _crear_agente(simulado, salidas, registrar=True)

    for esc in escenarios_var:
        falla_rag = int(esc.get("falla_rag", 0))
        fecha = date.fromisoformat(esc["fecha"])
        observaciones_grupo = []
        for idx_var, texto_var in enumerate(esc["variantes"]):
            for rep in range(repeticiones):
                usuario = f"var_{esc['id']}_{idx_var}_{rep}"
                sesion = f"s_{rep}"
                ag = _crear_agente(simulado, salidas, registrar=True, falla_rag=falla_rag) if falla_rag else agente_base
                r = ag.conversar(texto_var, usuario, sesion, fecha)
                checks = verificar(esc["esperado"], r, ag, usuario)
                ok = all(checks.values())
                corridas_totales += 1
                corridas_ok += int(ok)
                observaciones_grupo.append({
                    "variante_idx": idx_var,
                    "repeticion": rep + 1,
                    "mensaje": texto_var,
                    "estrategia": r.estrategia,
                    "intencion": r.intencion,
                    "herramientas": r.herramientas,
                    "derivado": r.derivado,
                    "latencia_ms": r.latencia_ms,
                    "ok": ok,
                    "checks": checks,
                    "texto": r.texto,
                })

        estrategias = {o["estrategia"] for o in observaciones_grupo}
        herr_sets = {tuple(o["herramientas"]) for o in observaciones_grupo}
        consist_est = 100.0 if len(estrategias) == 1 else round(
            (max(sum(1 for o in observaciones_grupo if o["estrategia"] == e) for e in estrategias) / len(observaciones_grupo)) * 100.0,
            2,
        )
        base_txt = observaciones_grupo[0]["texto"]
        sims = [_jaccard_palabras(base_txt, o["texto"]) for o in observaciones_grupo[1:]] or [1.0]
        sim_media = round((sum(sims) / len(sims)) * 100.0, 2)
        consistencias_estrategia.append(consist_est)
        consistencias_similitud.append(sim_media)

        grupos.append({
            "id": esc["id"],
            "nombre": esc["nombre"],
            "grupo_consistencia": esc["grupo_consistencia"],
            "corridas": len(observaciones_grupo),
            "precision_pct": round((sum(int(o["ok"]) for o in observaciones_grupo) / len(observaciones_grupo)) * 100.0, 2),
            "consistencia_estrategia_pct": consist_est,
            "consistencia_herramientas_unicas": len(herr_sets),
            "estabilidad_lexica_pct": sim_media,
            "latencia_media_ms": round(sum(o["latencia_ms"] for o in observaciones_grupo) / len(observaciones_grupo), 2),
        })

    return {
        "grupos_evaluados": len(grupos),
        "repeticiones_por_variante": repeticiones,
        "corridas_totales": corridas_totales,
        "corridas_ok": corridas_ok,
        "precision_variabilidad_pct": round((corridas_ok / corridas_totales) * 100.0, 2) if corridas_totales else 0.0,
        "consistencia_estrategia_media_pct": round(sum(consistencias_estrategia) / len(consistencias_estrategia), 2)
        if consistencias_estrategia
        else 0.0,
        "estabilidad_lexica_media_pct": round(sum(consistencias_similitud) / len(consistencias_similitud), 2)
        if consistencias_similitud
        else 0.0,
        "detalle_grupos": grupos,
    }


def _generar_resumen_md(reporte: dict) -> str:
    obs = reporte["observabilidad"]
    res = obs["resumen"]
    func = reporte["evaluacion_funcional"]
    var = reporte["evaluacion_variabilidad"]
    priv = obs["privacidad"]
    lineas = [
        f"# Reporte de Observabilidad del Agente ({reporte['modo']})",
        "",
        f"Fecha de ejecución: **{reporte['fecha_ejecucion']}**",
        "",
        "## 1. Métricas de Precisión, Consistencia y Errores (IE1)",
        f"- Precisión funcional (15 escenarios multi-turno): **{func['turnos_ok']}/{func['turnos']} ({func['precision_turnos_pct']}%)**",
        f"- Precisión bajo variabilidad de datos: **{var['corridas_ok']}/{var['corridas_totales']} ({var['precision_variabilidad_pct']}%)**",
        f"- Consistencia de estrategia ante variaciones: **{var['consistencia_estrategia_media_pct']}%**",
        f"- Estabilidad léxica entre variantes/repeticiones: **{var['estabilidad_lexica_media_pct']}%**",
        f"- Tasa de error en herramientas: **{res['tasa_error_herramientas_pct']}%** ({res['errores_herramientas_total']}/{res['ejecuciones_herramientas_total']})",
        f"- Tasa de replanificación: **{res['tasa_replanificacion_pct']}%** ({res['turnos_con_replan']} turnos)",
        f"- Tasa de respuestas con fuentes: **{res['tasa_con_fuentes_pct']}%**",
        "",
        "## 2. Métricas de Latencia y Uso de Recursos (IE2)",
        f"- Turnos registrados en logs: **{res['total_turnos']}**",
        f"- Latencia media: **{res['latencia_media_ms']} ms** · p50: **{res['latencia_p50_ms']} ms** · p95: **{res['latencia_p95_ms']} ms** · máx: **{res['latencia_max_ms']} ms**",
        f"- Memoria RAM media: **{res['ram_media_mb']} MB** · pico: **{res['ram_pico_mb']} MB**",
        f"- CPU medio del proceso: **{res['cpu_pct_medio']}%**",
        f"- Llamadas al LLM: **{res['llamadas_llm_total']}** (media **{res['llamadas_llm_media']}** / turno) · tokens estimados: **{res['tokens_estimados_total']}**",
        f"- Errores del LLM remoto: **{res.get('llm_errores_total', 0)}** · respuestas con respaldo local: "
        f"**{res.get('llm_fallbacks_total', 0)}** · disyuntor del LLM: **{reporte.get('disyuntor_llm', 'activo')}**"
        + (" · *LLM caído inyectado*" if reporte.get("falla_llm_inyectada") else ""),
        "",
        "## 3. Cuellos de Botella y Anomalías Detectadas (IE3)",
    ]
    for c in obs["cuellos_de_botella"]:
        lineas.append(f"- **{c['componente']}**: {c['impacto']} — {c['motivo']}")
    if obs["anomalias"]:
        lineas.append(f"- Anomalías totales registradas: **{len(obs['anomalias'])}**")
        for a in obs["anomalias"][:8]:
            lineas.append(f"  - `[{a['severidad'].upper()}]` ({a['tipo']}): {a['detalle']}")
    lineas += [
        "",
        "## 4. Auditoría de Seguridad y Privacidad (IE8)",
        f"- Bloqueos por *prompt injection*: **{res['bloqueos_seguridad']}**",
        f"- Eventos con datos personales enmascarados antes del agente/logs: **{res['eventos_pii_enmascarados']}**",
        f"- Cumplimiento PII en `logs/agente.jsonl`: **{priv['tasa_cumplimiento_pct']}%** ({priv['incidentes_fuga_pii']} fugas detectadas)",
        "",
        "## 5. Recomendaciones de Optimización (IE5, IE7)",
    ]
    for rec in obs["recomendaciones"]:
        lineas.append(f"- {rec}")
    return "\n".join(lineas) + "\n"


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--simulado", action="store_true", help="Usa RAG simulado (sin ChromaDB ni embeddings)")
    ap.add_argument("--repeticiones", type=int, default=2, help="Repeticiones por cada variante de entrada")
    ap.add_argument("--limpiar-logs", action="store_true", help="Reinicia logs/agente.jsonl y logs/trazas_spans.jsonl antes de evaluar")
    # EP3 · disyuntor del LLM
    ap.add_argument("--falla-llm", action="store_true", help="Inyecta un LLM caído (como GitHub Models retirado)")
    ap.add_argument("--demora-llm-ms", type=int, default=400, help="Demora de cada llamada fallida al LLM inyectado")
    ap.add_argument("--sin-disyuntor", action="store_true", help="Desactiva el disyuntor del LLM (mide el ANTES)")
    args = ap.parse_args()
    INYECCION_LLM.update(activa=args.falla_llm, demora_ms=args.demora_llm_ms)
    DISYUNTOR.reiniciar()

    if args.limpiar_logs:
        for ruta in (AGENTE_LOG_PATH, SPANS_LOG_PATH):
            if ruta.exists():
                ruta.unlink()

    from src.llm import hay_token
    modo = "simulado" if args.simulado else ("real_llm" if hay_token() else "real_local")
    # EP3: las corridas con el LLM caído se guardan aparte para comparar antes / después
    sufijo = ("_falla_llm" if args.falla_llm else "") + ("_sin_disyuntor" if args.sin_disyuntor else "")
    esc_func = json.loads((ROOT / "evaluacion" / "escenarios_agente.json").read_text(encoding="utf-8"))
    esc_var = json.loads((ROOT / "evaluacion" / "escenarios_variabilidad.json").read_text(encoding="utf-8"))

    lineas_antes = len(cargar_jsonl(AGENTE_LOG_PATH))
    spans_antes = len(cargar_jsonl(SPANS_LOG_PATH))

    with tempfile.TemporaryDirectory() as tmp:
        agente_func = _crear_agente(args.simulado, Path(tmp), registrar=True)
        res_func = evaluar_funcionales(agente_func, esc_func)
        res_var = evaluar_variabilidad(args.simulado, Path(tmp), esc_var, max(1, args.repeticiones))

    eventos_nuevos = cargar_jsonl(AGENTE_LOG_PATH)[lineas_antes:]
    spans_nuevos = cargar_jsonl(SPANS_LOG_PATH)[spans_antes:]
    analisis = analizar_observabilidad(eventos_nuevos, spans_nuevos)

    reporte = {
        "modo": modo,
        "fecha_ejecucion": date.today().isoformat(),
        "evaluacion_funcional": res_func,
        "evaluacion_variabilidad": res_var,
        "observabilidad": analisis,
        "disyuntor_llm": "desactivado" if args.sin_disyuntor else "activo",
        "falla_llm_inyectada": args.falla_llm,
    }
    ruta_json = ROOT / "evaluacion" / f"reporte_observabilidad_{modo}{sufijo}.json"
    ruta_json.write_text(json.dumps(reporte, indent=2, ensure_ascii=False), encoding="utf-8")

    (ROOT / "evidencia").mkdir(exist_ok=True)
    ruta_md = ROOT / "evidencia" / f"analisis_observabilidad_{modo}{sufijo}.md"
    ruta_md.write_text(_generar_resumen_md(reporte), encoding="utf-8")

    print(f"[OK] Modo: {modo}{sufijo}")
    print(f"[OK] Funcional: {res_func['turnos_ok']}/{res_func['turnos']} turnos ({res_func['precision_turnos_pct']}%)")
    print(
        f"[OK] Variabilidad: {res_var['corridas_ok']}/{res_var['corridas_totales']} corridas "
        f"({res_var['precision_variabilidad_pct']}%) · Consistencia estrategia: "
        f"{res_var['consistencia_estrategia_media_pct']}%"
    )
    print(
        f"[OK] Latencia p50={analisis['resumen']['latencia_p50_ms']} ms · "
        f"p95={analisis['resumen']['latencia_p95_ms']} ms · "
        f"RAM pico={analisis['resumen']['ram_pico_mb']} MB · "
        f"Fugas PII={analisis['privacidad']['incidentes_fuga_pii']}"
    )
    print(f"[OK] LLM: errores={analisis['resumen'].get('llm_errores_total', 0)} · "
          f"respaldo local={analisis['resumen'].get('llm_fallbacks_total', 0)} · "
          f"disyuntor={'desactivado' if args.sin_disyuntor else 'activo'}")
    print(f"[OK] Reporte JSON: {ruta_json}")
    print(f"[OK] Análisis MD:  {ruta_md}")


if __name__ == "__main__":
    main()
