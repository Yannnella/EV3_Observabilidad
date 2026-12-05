"""Observabilidad, trazabilidad por spans y análisis de logs del agente (EP3, IE1–IE4, IE6–IE8)."""
from contextlib import contextmanager
import json
import statistics
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from . import guardrails
from .config import (
    AGENTE_LOG_PATH,
    SPANS_LOG_PATH,
    UMBRAL_ERROR_HERRAMIENTA,
    UMBRAL_LATENCIA_ANOMALA_MS,
    UMBRAL_MEMORIA_ALTA_MB,
)

try:
    import psutil

    _PROCESO = psutil.Process()
except Exception:  # pragma: no cover
    psutil = None
    _PROCESO = None


def estimar_tokens(texto: str) -> int:
    """Estimación liviana de tokens (~4 caracteres/token en español) cuando no hay metadatos del LLM."""
    if not texto:
        return 0
    return max(1, round(len(texto) / 4))


def medir_recursos_inicio() -> dict:
    """Toma una instantánea de RAM y CPU del proceso antes de ejecutar el turno."""
    if _PROCESO is None:
        return {"ram_rss_mb": 0.0, "cpu_s": 0.0, "hilos": 1}
    try:
        mem = _PROCESO.memory_info().rss / (1024 * 1024)
        cpu = _PROCESO.cpu_times()
        return {
            "ram_rss_mb": round(mem, 2),
            "cpu_s": float(cpu.user + cpu.system),
            "hilos": int(_PROCESO.num_threads()),
        }
    except Exception:  # pragma: no cover
        return {"ram_rss_mb": 0.0, "cpu_s": 0.0, "hilos": 1}


def medir_recursos_fin(inicio: dict, duracion_s: float) -> dict:
    """Calcula consumo de memoria y CPU observado durante el turno."""
    if _PROCESO is None:
        return {"ram_rss_mb": 0.0, "ram_delta_mb": 0.0, "cpu_tiempo_ms": 0.0, "cpu_pct": 0.0, "hilos": 1}
    try:
        mem_fin = _PROCESO.memory_info().rss / (1024 * 1024)
        cpu_fin = _PROCESO.cpu_times()
        cpu_delta_s = max(0.0, float(cpu_fin.user + cpu_fin.system) - inicio.get("cpu_s", 0.0))
        nucleos = max(1, psutil.cpu_count() or 1)
        cpu_pct = round((cpu_delta_s / (max(duracion_s, 0.001) * nucleos)) * 100.0, 1)
        return {
            "ram_rss_mb": round(mem_fin, 2),
            "ram_delta_mb": round(mem_fin - inicio.get("ram_rss_mb", mem_fin), 3),
            "cpu_tiempo_ms": round(cpu_delta_s * 1000.0, 2),
            "cpu_pct": min(cpu_pct, 100.0),
            "hilos": int(_PROCESO.num_threads()),
        }
    except Exception:  # pragma: no cover
        return {"ram_rss_mb": 0.0, "ram_delta_mb": 0.0, "cpu_tiempo_ms": 0.0, "cpu_pct": 0.0, "hilos": 1}


def _sanitizar_valor(v: Any) -> Any:
    """Garantiza que ningún atributo de traza o log almacene RUT o correo sin enmascarar."""
    if isinstance(v, str):
        return guardrails.enmascarar(v)
    if isinstance(v, dict):
        return {k: _sanitizar_valor(val) for k, val in v.items()}
    if isinstance(v, list):
        return [_sanitizar_valor(item) for item in v]
    return v


class RastreadorTurno:
    """Registra spans jerárquicos (estilo OpenTelemetry) y métricas por etapa dentro de un turno."""

    def __init__(self, trace_id: Optional[str] = None):
        self.trace_id = trace_id or uuid.uuid4().hex[:16]
        self.t0 = time.perf_counter()
        self.inicio_rec = medir_recursos_inicio()
        self.spans: list[dict] = []
        self._pila: list[str] = []
        self.latencias_etapas: dict[str, float] = {}
        self.errores_herramientas = 0
        self.reintentos = 0

    @contextmanager
    def span(self, nombre: str, categoria: str = "etapa", atributos: Optional[dict] = None):
        span_id = uuid.uuid4().hex[:12]
        parent_id = self._pila[-1] if self._pila else None
        t_inicio = time.perf_counter()
        inicio_rel_ms = round((t_inicio - self.t0) * 1000.0, 2)
        estado_box = {"estado": "ok", "error": None}
        attrs = _sanitizar_valor(atributos or {})
        self._pila.append(span_id)
        try:
            yield estado_box
        except Exception as exc:
            estado_box["estado"] = "error"
            estado_box["error"] = f"{type(exc).__name__}: {str(exc)[:140]}"
            raise
        finally:
            self._pila.pop()
            duracion_ms = round((time.perf_counter() - t_inicio) * 1000.0, 2)
            registro = {
                "trace_id": self.trace_id,
                "span_id": span_id,
                "parent_span_id": parent_id,
                "nombre": nombre,
                "categoria": categoria,
                "inicio_ms": inicio_rel_ms,
                "duracion_ms": duracion_ms,
                "estado": estado_box["estado"],
                "error": _sanitizar_valor(estado_box["error"]) if estado_box["error"] else None,
                "atributos": attrs,
            }
            self.spans.append(registro)
            if categoria == "etapa":
                self.latencias_etapas[nombre] = round(
                    self.latencias_etapas.get(nombre, 0.0) + duracion_ms, 2
                )

    def finalizar(self) -> dict:
        duracion_s = max(time.perf_counter() - self.t0, 0.0001)
        return {
            "trace_id": self.trace_id,
            "latencia_ms": int(round(duracion_s * 1000.0)),
            "latencias_etapas": dict(self.latencias_etapas),
            "recursos": medir_recursos_fin(self.inicio_rec, duracion_s),
            "spans": list(self.spans),
            "errores_herramientas": self.errores_herramientas,
            "reintentos": self.reintentos,
        }


def registrar_telemetria(
    evento: dict,
    spans: Optional[list] = None,
    ruta_eventos: Path = AGENTE_LOG_PATH,
    ruta_spans: Path = SPANS_LOG_PATH,
) -> None:
    """Persiste el evento del turno y sus spans detallados en JSONL sin datos personales."""
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    evento_limpio = _sanitizar_valor({"ts": ts, **evento})
    try:
        ruta_eventos.parent.mkdir(parents=True, exist_ok=True)
        with open(ruta_eventos, "a", encoding="utf-8") as f:
            f.write(json.dumps(evento_limpio, ensure_ascii=False) + "\n")
        if spans:
            ruta_spans.parent.mkdir(parents=True, exist_ok=True)
            with open(ruta_spans, "a", encoding="utf-8") as f:
                for sp in spans:
                    sp_limpio = _sanitizar_valor({"ts": ts, **sp})
                    f.write(json.dumps(sp_limpio, ensure_ascii=False) + "\n")
    except OSError:
        pass


def cargar_jsonl(ruta: Path) -> list[dict]:
    """Lee un archivo JSONL de forma tolerante a líneas vacías o corruptas."""
    if not ruta.exists():
        return []
    registros = []
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        texto = linea.strip()
        if not texto:
            continue
        try:
            registros.append(json.loads(texto))
        except json.JSONDecodeError:
            continue
    return registros


def percentil(valores: list[float], p: float) -> float:
    """Calcula el percentil p (0–100) con interpolación lineal."""
    if not valores:
        return 0.0
    ordenados = sorted(float(v) for v in valores)
    if len(ordenados) == 1:
        return round(ordenados[0], 2)
    k = (len(ordenados) - 1) * (p / 100.0)
    f = int(k)
    c = min(f + 1, len(ordenados) - 1)
    if f == c:
        return round(ordenados[f], 2)
    return round(ordenados[f] + (ordenados[c] - ordenados[f]) * (k - f), 2)


def auditar_privacidad(eventos: list[dict]) -> dict:
    """Verifica que los logs persistidos no contengan RUT ni correos sin enmascarar."""
    fugas = []
    for idx, ev in enumerate(eventos):
        texto_plano = json.dumps(ev, ensure_ascii=False)
        hallados = []
        if guardrails._RUT.search(texto_plano):
            hallados.append("RUT")
        if guardrails._CORREO.search(texto_plano):
            hallados.append("correo")
        if hallados:
            fugas.append({
                "indice": idx,
                "trace_id": ev.get("trace_id", ""),
                "ts": ev.get("ts", ""),
                "tipos": hallados,
            })
    total = len(eventos)
    tasa = round(((total - len(fugas)) / total) * 100.0, 2) if total else 100.0
    return {
        "eventos_auditados": total,
        "incidentes_fuga_pii": len(fugas),
        "tasa_cumplimiento_pct": tasa,
        "detalle_fugas": fugas[:20],
    }


def analizar_observabilidad(
    eventos: list[dict],
    spans: Optional[list[dict]] = None,
    umbral_latencia_ms: int = UMBRAL_LATENCIA_ANOMALA_MS,
) -> dict:
    """Analiza registros de ejecución para extraer KPIs, cuellos de botella, anomalías y recomendaciones."""
    spans = spans or []
    total = len(eventos)
    if total == 0:
        return {
            "resumen": {
                "total_turnos": 0,
                "latencia_media_ms": 0.0,
                "latencia_p50_ms": 0.0,
                "latencia_p95_ms": 0.0,
                "latencia_p99_ms": 0.0,
                "latencia_max_ms": 0.0,
                "tasa_error_herramientas_pct": 0.0,
                "tasa_replanificacion_pct": 0.0,
                "tasa_derivacion_pct": 0.0,
                "tasa_con_fuentes_pct": 0.0,
                "bloqueos_seguridad": 0,
                "eventos_pii_enmascarados": 0,
                "llamadas_llm_total": 0,
                "llamadas_llm_media": 0.0,
                "llm_errores_total": 0,
                "llm_fallbacks_total": 0,
                "tokens_estimados_total": 0,
                "ram_media_mb": 0.0,
                "ram_pico_mb": 0.0,
                "cpu_pct_medio": 0.0,
            },
            "por_estrategia": [],
            "por_etapa": [],
            "por_herramienta": [],
            "anomalias": [],
            "cuellos_de_botella": [],
            "privacidad": auditar_privacidad([]),
            "recomendaciones": ["No hay registros aún. Ejecuta `python scripts/evaluar_observabilidad.py` o usa el chat."],
        }

    latencias = [float(e.get("latencia_ms", 0)) for e in eventos]
    llamadas_llm = [int(e.get("llamadas_llm", 0)) for e in eventos]
    tokens = [int(e.get("tokens_estimados", 0)) for e in eventos]
    rams = [float((e.get("recursos") or {}).get("ram_rss_mb", 0.0)) for e in eventos if e.get("recursos")]
    cpus = [float((e.get("recursos") or {}).get("cpu_pct", 0.0)) for e in eventos if e.get("recursos")]

    errores_herr = sum(int(e.get("errores_herramientas", 0)) for e in eventos)
    total_herr = sum(len(e.get("plan", [])) for e in eventos)
    replanes = sum(1 for e in eventos if e.get("replanes", 0) > 0)
    derivados = sum(1 for e in eventos if e.get("derivado"))
    con_fuentes = sum(1 for e in eventos if e.get("n_fuentes", 0) > 0)
    bloqueos = sum(1 for e in eventos if e.get("estrategia") == "bloqueada" or e.get("intencion") == "inyeccion")
    pii_detectados = sum(1 for e in eventos if e.get("datos_sensibles"))

    resumen = {
        "total_turnos": total,
        "latencia_media_ms": round(statistics.mean(latencias), 2),
        "latencia_p50_ms": percentil(latencias, 50),
        "latencia_p95_ms": percentil(latencias, 95),
        "latencia_p99_ms": percentil(latencias, 99),
        "latencia_max_ms": round(max(latencias), 2),
        "errores_herramientas_total": errores_herr,
        "ejecuciones_herramientas_total": total_herr,
        "tasa_error_herramientas_pct": round((errores_herr / total_herr) * 100.0, 2) if total_herr else 0.0,
        "turnos_con_replan": replanes,
        "tasa_replanificacion_pct": round((replanes / total) * 100.0, 2),
        "derivaciones_total": derivados,
        "tasa_derivacion_pct": round((derivados / total) * 100.0, 2),
        "tasa_con_fuentes_pct": round((con_fuentes / total) * 100.0, 2),
        "bloqueos_seguridad": bloqueos,
        "eventos_pii_enmascarados": pii_detectados,
        "llamadas_llm_total": sum(llamadas_llm),
        "llamadas_llm_media": round(statistics.mean(llamadas_llm), 2),
        # EP3 · disyuntor del LLM: errores del LLM remoto y veces que se usó el respaldo local
        "llm_errores_total": sum(int(e.get("llm_errores", 0)) for e in eventos),
        "llm_fallbacks_total": sum(int(e.get("llm_fallbacks", 0)) for e in eventos),
        "tokens_estimados_total": sum(tokens),
        "ram_media_mb": round(statistics.mean(rams), 2) if rams else 0.0,
        "ram_pico_mb": round(max(rams), 2) if rams else 0.0,
        "cpu_pct_medio": round(statistics.mean(cpus), 2) if cpus else 0.0,
    }

    # --- Desglose por estrategia ---
    grupos_est: dict[str, list[dict]] = {}
    for ev in eventos:
        grupos_est.setdefault(ev.get("estrategia") or "desconocida", []).append(ev)
    por_estrategia = []
    for est, lista in sorted(grupos_est.items()):
        lats = [float(x.get("latencia_ms", 0)) for x in lista]
        por_estrategia.append({
            "estrategia": est,
            "turnos": len(lista),
            "latencia_media_ms": round(statistics.mean(lats), 2),
            "latencia_p95_ms": percentil(lats, 95),
            "replanes": sum(int(x.get("replanes", 0)) for x in lista),
            "errores": sum(int(x.get("errores_herramientas", 0)) for x in lista),
            "derivaciones": sum(1 for x in lista if x.get("derivado")),
        })

    # --- Desglose por etapa ---
    etapas_vals: dict[str, list[float]] = {}
    for ev in eventos:
        for etapa, ms in (ev.get("latencias_etapas") or {}).items():
            etapas_vals.setdefault(etapa, []).append(float(ms))
    total_media_etapas = sum(statistics.mean(v) for v in etapas_vals.values()) or 1.0
    por_etapa = []
    for etapa, vals in sorted(etapas_vals.items(), key=lambda kv: statistics.mean(kv[1]), reverse=True):
        media = round(statistics.mean(vals), 2)
        por_etapa.append({
            "etapa": etapa,
            "muestras": len(vals),
            "latencia_media_ms": media,
            "latencia_p95_ms": percentil(vals, 95),
            "latencia_max_ms": round(max(vals), 2),
            "participacion_pct": round((media / total_media_etapas) * 100.0, 1),
        })

    # --- Desglose por herramienta ---
    herr_stats: dict[str, dict] = {}
    spans_herr = [s for s in spans if s.get("categoria") == "herramienta"]
    for sp in spans_herr:
        h = herr_stats.setdefault(sp["nombre"], {"duraciones": [], "errores": 0, "llamadas": 0})
        h["llamadas"] += 1
        h["duraciones"].append(float(sp.get("duracion_ms", 0.0)))
        if sp.get("estado") == "error":
            h["errores"] += 1
    if not herr_stats:
        for ev in eventos:
            for item in ev.get("plan", []):
                nombre, _, est = str(item).partition(":")
                h = herr_stats.setdefault(nombre, {"duraciones": [], "errores": 0, "llamadas": 0})
                h["llamadas"] += 1
                if est == "fallido":
                    h["errores"] += 1

    por_herramienta = []
    for nombre, d in sorted(herr_stats.items(), key=lambda kv: kv[1]["llamadas"], reverse=True):
        durs = d["duraciones"]
        por_herramienta.append({
            "herramienta": nombre,
            "llamadas": d["llamadas"],
            "errores": d["errores"],
            "tasa_error_pct": round((d["errores"] / d["llamadas"]) * 100.0, 2) if d["llamadas"] else 0.0,
            "latencia_media_ms": round(statistics.mean(durs), 2) if durs else 0.0,
            "latencia_p95_ms": percentil(durs, 95) if durs else 0.0,
            "latencia_max_ms": round(max(durs), 2) if durs else 0.0,
        })

    # --- Detección de anomalías ---
    anomalias = []
    p95_global = resumen["latencia_p95_ms"]
    corte_latencia = max(float(umbral_latencia_ms), p95_global * 1.25) if total >= 5 else float(umbral_latencia_ms)
    for ev in eventos:
        tid = ev.get("trace_id", "")
        ts = ev.get("ts", "")
        lat = float(ev.get("latencia_ms", 0))
        if lat >= corte_latencia and lat > 0:
            anomalias.append({
                "tipo": "latencia_alta",
                "severidad": "alta" if lat >= corte_latencia * 1.5 else "media",
                "trace_id": tid,
                "ts": ts,
                "detalle": f"Latencia {lat:.0f} ms superó el umbral ({corte_latencia:.0f} ms) en intención '{ev.get('intencion')}'",
                "valor": lat,
            })
        if ev.get("errores_herramientas", 0) > 0:
            anomalias.append({
                "tipo": "error_herramienta",
                "severidad": "alta",
                "trace_id": tid,
                "ts": ts,
                "detalle": f"{ev['errores_herramientas']} falla(s) en herramientas ({', '.join(ev.get('plan', []))})",
                "valor": ev["errores_herramientas"],
            })
        if ev.get("llm_errores", 0) > 0:  # EP3: falla del LLM remoto (abre el disyuntor)
            anomalias.append({
                "tipo": "llm_error",
                "severidad": "alta",
                "trace_id": tid,
                "ts": ts,
                "detalle": f"{ev['llm_errores']} error(es) del LLM remoto; se usó el respaldo local "
                           f"({ev.get('llm_fallbacks', 0)} vez/veces)",
                "valor": ev["llm_errores"],
            })
        if ev.get("intencion") == "inyeccion":
            anomalias.append({
                "tipo": "seguridad_inyeccion",
                "severidad": "alta",
                "trace_id": tid,
                "ts": ts,
                "detalle": "Intento de prompt injection bloqueado por guardrails antes del Manager",
                "valor": 1,
            })
        if ev.get("datos_sensibles"):
            anomalias.append({
                "tipo": "privacidad_pii_enmascarado",
                "severidad": "info",
                "trace_id": tid,
                "ts": ts,
                "detalle": f"Datos sensibles enmascarados automáticamente: {', '.join(ev['datos_sensibles'])}",
                "valor": len(ev["datos_sensibles"]),
            })
        ram = float((ev.get("recursos") or {}).get("ram_rss_mb", 0.0))
        if ram > UMBRAL_MEMORIA_ALTA_MB:
            anomalias.append({
                "tipo": "memoria_alta",
                "severidad": "media",
                "trace_id": tid,
                "ts": ts,
                "detalle": f"Uso de RAM ({ram:.1f} MB) superó umbral ({UMBRAL_MEMORIA_ALTA_MB:.0f} MB)",
                "valor": ram,
            })

    # --- Cuellos de botella ---
    cuellos = []
    if por_etapa:
        top_etapa = por_etapa[0]
        cuellos.append({
            "componente": f"Etapa: {top_etapa['etapa']}",
            "impacto": f"{top_etapa['participacion_pct']}% del tiempo de etapas (media {top_etapa['latencia_media_ms']} ms, p95 {top_etapa['latencia_p95_ms']} ms)",
            "motivo": "Concentra la mayor proporción de latencia por turno.",
        })
    lenta_herr = max(por_herramienta, key=lambda x: x["latencia_p95_ms"], default=None)
    if lenta_herr and lenta_herr["latencia_p95_ms"] > 0:
        cuellos.append({
            "componente": f"Herramienta: {lenta_herr['herramienta']}",
            "impacto": f"p95 {lenta_herr['latencia_p95_ms']} ms · máx {lenta_herr['latencia_max_ms']} ms",
            "motivo": "Herramienta con mayor cola de latencia (búsqueda vectorial / I/O).",
        })
    for h in por_herramienta:
        if h["tasa_error_pct"] > UMBRAL_ERROR_HERRAMIENTA * 100:
            cuellos.append({
                "componente": f"Fallas en {h['herramienta']}",
                "impacto": f"{h['errores']}/{h['llamadas']} fallas ({h['tasa_error_pct']}%)",
                "motivo": "Supera el umbral tolerado de error y activa reintentos/replanificación.",
            })

    privacidad = auditar_privacidad(eventos)

    # --- Recomendaciones fundamentadas ---
    recomendaciones = []
    if por_etapa and por_etapa[0]["etapa"] == "ejecucion":
        recomendaciones.append(
            f"Optimizar la etapa de ejecución ({por_etapa[0]['participacion_pct']}% de la latencia): "
            "incorporar caché semántico o caché LRU para consultas repetitivas de `buscar_normativa`."
        )
    if resumen["tasa_error_herramientas_pct"] > 0:
        recomendaciones.append(
            f"Se observó un {resumen['tasa_error_herramientas_pct']}% de error en herramientas: "
            "agregar backoff exponencial corto y circuit breaker antes de escalar a derivación."
        )
    if resumen["tasa_replanificacion_pct"] > 15:
        recomendaciones.append(
            f"La tasa de replanificación alcanzó {resumen['tasa_replanificacion_pct']}%: "
            "validar fechas y requisitos previos antes de construir planes completos de inscripción."
        )
    if resumen["ram_pico_mb"] > 450:
        recomendaciones.append(
            f"El pico de memoria del proceso llegó a {resumen['ram_pico_mb']} MB por el modelo local de embeddings: "
            "desacoplar el servicio de embeddings/ChromaDB en un microservicio independiente para escalar horizontalmente."
        )
    if privacidad["incidentes_fuga_pii"] == 0:
        recomendaciones.append(
            "Auditoría de privacidad limpia (0 fugas de RUT/correo en logs): mantener el enmascaramiento "
            "determinista previo al registro y sumar rotación automática/retención limitada de logs en producción."
        )
    else:
        recomendaciones.append(
            f"ALERTA: Se detectaron {privacidad['incidentes_fuga_pii']} posibles fugas PII en logs; "
            "ampliar expresiones regulares de enmascaramiento antes de persistir eventos."
        )

    return {
        "resumen": resumen,
        "por_estrategia": por_estrategia,
        "por_etapa": por_etapa,
        "por_herramienta": por_herramienta,
        "anomalias": anomalias,
        "cuellos_de_botella": cuellos,
        "privacidad": privacidad,
        "recomendaciones": recomendaciones,
    }
