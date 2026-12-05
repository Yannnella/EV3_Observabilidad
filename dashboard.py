"""Dashboard interactivo de observabilidad del Agente Duoc UC (EP3, IE4).

Ejecución directa:
    streamlit run dashboard.py
También se integra automáticamente como página en `streamlit run app.py` vía `pages/1_Observabilidad.py`.
"""
import json
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from src.config import AGENTE_LOG_PATH, OBSERVABILIDAD_DIR, SPANS_LOG_PATH, UMBRAL_LATENCIA_ANOMALA_MS
from src.observabilidad import analizar_observabilidad, cargar_jsonl

COLORES_ESTADO = {
    "ok": "#2ca02c",
    "error": "#d62728",
    "pausado": "#ff7f0e",
    "bloqueado": "#9467bd",
}


def _cargar_reportes() -> dict[str, dict]:
    reportes = {}
    if OBSERVABILIDAD_DIR.exists():
        for ruta in sorted(OBSERVABILIDAD_DIR.glob("reporte_observabilidad_*.json")):
            try:
                data = json.loads(ruta.read_text(encoding="utf-8"))
                reportes[ruta.stem.replace("reporte_observabilidad_", "")] = data
            except Exception:
                continue
    return reportes


def _filtrar_eventos(eventos: list[dict], estrategias: list[str], intenciones: list[str], solo_incidentes: bool) -> list[dict]:
    filtrados = []
    for ev in eventos:
        if estrategias and ev.get("estrategia") not in estrategias:
            continue
        if intenciones and ev.get("intencion") not in intenciones:
            continue
        if solo_incidentes:
            es_inc = (
                ev.get("errores_herramientas", 0) > 0
                or ev.get("replanes", 0) > 0
                or ev.get("derivado")
                or ev.get("estrategia") == "bloqueada"
                or bool(ev.get("datos_sensibles"))
            )
            if not es_inc:
                continue
        filtrados.append(ev)
    return filtrados


def render_dashboard(configurar_pagina: bool = True) -> None:
    if configurar_pagina:
        st.set_page_config(
            page_title="Observabilidad · Agente Duoc UC (EP3)",
            page_icon="📊",
            layout="wide",
        )

    st.title("📊 Dashboard de Observabilidad y Trazabilidad · Agente Duoc UC")
    st.caption(
        "Evaluación Parcial N°3 (ISY1010) · Monitoreo de precisión, consistencia, latencia, "
        "errores, uso de recursos, seguridad y trazas por span (modo local sin datos personales)."
    )

    eventos_raw = cargar_jsonl(AGENTE_LOG_PATH)
    spans_raw = cargar_jsonl(SPANS_LOG_PATH)
    reportes = _cargar_reportes()

    # ------------------------------------------------------------------ Sidebar
    with st.sidebar:
        st.header("🎛️ Filtros de Observabilidad")
        if st.button("🔄 Recargar logs y reportes", use_container_width=True):
            st.rerun()

        todas_estrategias = sorted({e.get("estrategia", "desconocida") for e in eventos_raw})
        estrategias_sel = st.multiselect("Estrategia", todas_estrategias, default=todas_estrategias)

        todas_intenciones = sorted({e.get("intencion", "desconocida") for e in eventos_raw})
        intenciones_sel = st.multiselect("Intención", todas_intenciones, default=todas_intenciones)

        umbral_lat = st.slider(
            "Umbral alerta de latencia (ms)",
            min_value=100,
            max_value=5000,
            value=int(UMBRAL_LATENCIA_ANOMALA_MS),
            step=50,
        )
        solo_incidentes = st.checkbox("Solo turnos con incidentes / alertas", value=False)

        st.divider()
        st.caption(f"📁 Logs: `{AGENTE_LOG_PATH.name}` ({len(eventos_raw)} turnos)")
        st.caption(f"🧵 Spans: `{SPANS_LOG_PATH.name}` ({len(spans_raw)} spans)")

    if not eventos_raw:
        st.warning(
            "Aún no hay registros en `logs/agente.jsonl`. Ejecuta "
            "`python scripts/evaluar_observabilidad.py` o conversa con el agente en `app.py`."
        )
        return

    eventos = _filtrar_eventos(eventos_raw, estrategias_sel, intenciones_sel, solo_incidentes)
    trace_ids_activos = {e.get("trace_id") for e in eventos if e.get("trace_id")}
    spans = [s for s in spans_raw if s.get("trace_id") in trace_ids_activos] if trace_ids_activos else spans_raw
    analisis = analizar_observabilidad(eventos, spans, umbral_latencia_ms=umbral_lat)
    res = analisis["resumen"]

    if not eventos:
        st.info("No hay turnos que coincidan con los filtros seleccionados.")
        return

    tabs = st.tabs([
        "📈 Resumen Ejecutivo",
        "🎯 Precisión y Consistencia",
        "⏱️ Latencia y Recursos",
        "🚨 Errores, Anomalías y Seguridad",
        "🔍 Explorador de Trazas (Spans)",
        "🧭 Recomendaciones",
    ])

    # ======================================================= TAB 1: RESUMEN
    with tabs[0]:
        c1, c2, c3, c4, c5, c6 = st.columns(6)
        c1.metric("Turnos analizados", res["total_turnos"])
        c2.metric("Latencia p50 / p95", f"{res['latencia_p50_ms']:.0f} / {res['latencia_p95_ms']:.0f} ms")
        c3.metric("Error herramientas", f"{res['tasa_error_herramientas_pct']}%",
                  delta=f"{res['errores_herramientas_total']} falla(s)", delta_color="inverse")
        c4.metric("Tasa replanificación", f"{res['tasa_replanificacion_pct']}%",
                  delta=f"{res['turnos_con_replan']} turnos")
        c5.metric("RAM media / pico", f"{res['ram_media_mb']:.0f} / {res['ram_pico_mb']:.0f} MB")
        priv = analisis["privacidad"]
        c6.metric("Cumplimiento PII", f"{priv['tasa_cumplimiento_pct']}%",
                  delta=f"{priv['incidentes_fuga_pii']} fugas", delta_color="normal")

        col_a, col_b = st.columns(2)
        with col_a:
            df_est = pd.DataFrame(analisis["por_estrategia"])
            if not df_est.empty:
                fig_est = px.pie(
                    df_est,
                    names="estrategia",
                    values="turnos",
                    title="Distribución de Estrategias de Orquestación",
                    hole=0.45,
                )
                st.plotly_chart(fig_est, use_container_width=True)
        with col_b:
            df_int = pd.Series([e.get("intencion", "otro") for e in eventos]).value_counts().reset_index()
            df_int.columns = ["intencion", "turnos"]
            fig_int = px.bar(
                df_int,
                x="turnos",
                y="intencion",
                orientation="h",
                title="Consultas por Intención Detectada",
                text="turnos",
            )
            fig_int.update_layout(yaxis={"categoryorder": "total ascending"})
            st.plotly_chart(fig_int, use_container_width=True)

        st.subheader("Métricas por Estrategia")
        st.dataframe(pd.DataFrame(analisis["por_estrategia"]), use_container_width=True, hide_index=True)

    # ======================================================= TAB 2: PRECISIÓN Y CONSISTENCIA
    with tabs[1]:
        if not reportes:
            st.info(
                "No se encontraron reportes de variabilidad (`evaluacion/reporte_observabilidad_*.json`). "
                "Ejecuta `python scripts/evaluar_observabilidad.py`."
            )
        else:
            modo_rep = st.selectbox("Reporte de evaluación", list(reportes.keys()))
            rep = reportes[modo_rep]
            func = rep["evaluacion_funcional"]
            var = rep["evaluacion_variabilidad"]

            k1, k2, k3, k4 = st.columns(4)
            k1.metric("Precisión funcional (15 esc.)", f"{func['precision_turnos_pct']}%",
                      f"{func['turnos_ok']}/{func['turnos']} turnos")
            k2.metric("Precisión bajo variabilidad", f"{var['precision_variabilidad_pct']}%",
                      f"{var['corridas_ok']}/{var['corridas_totales']} corridas")
            k3.metric("Consistencia de estrategia", f"{var['consistencia_estrategia_media_pct']}%")
            k4.metric("Estabilidad léxica", f"{var['estabilidad_lexica_media_pct']}%")

            df_grupos = pd.DataFrame(var["detalle_grupos"])
            if not df_grupos.empty:
                fig_var = px.bar(
                    df_grupos,
                    x="id",
                    y=["precision_pct", "consistencia_estrategia_pct", "estabilidad_lexica_pct"],
                    barmode="group",
                    title=f"Precisión y Consistencia por Grupo de Variabilidad ({modo_rep})",
                    labels={"value": "%", "id": "Escenario", "variable": "Métrica"},
                )
                st.plotly_chart(fig_var, use_container_width=True)
                st.dataframe(df_grupos, use_container_width=True, hide_index=True)

            st.subheader("Cumplimiento por Criterio Funcional (EP2 + EP3)")
            df_crit = pd.DataFrame(
                [{"Criterio": k, "Aprobados": v} for k, v in func.get("por_criterio", {}).items()]
            )
            st.dataframe(df_crit, use_container_width=True, hide_index=True)

    # ======================================================= TAB 3: LATENCIA Y RECURSOS
    with tabs[2]:
        df_ev = pd.DataFrame([
            {
                "orden": i + 1,
                "ts": e.get("ts", ""),
                "trace_id": e.get("trace_id", ""),
                "estrategia": e.get("estrategia", ""),
                "intencion": e.get("intencion", ""),
                "latencia_ms": e.get("latencia_ms", 0),
                "llamadas_llm": e.get("llamadas_llm", 0),
                "tokens_estimados": e.get("tokens_estimados", 0),
                "ram_rss_mb": (e.get("recursos") or {}).get("ram_rss_mb", 0.0),
                "cpu_pct": (e.get("recursos") or {}).get("cpu_pct", 0.0),
            }
            for i, e in enumerate(eventos)
        ])

        c_lat1, c_lat2 = st.columns(2)
        with c_lat1:
            fig_box = px.box(
                df_ev,
                x="estrategia",
                y="latencia_ms",
                color="estrategia",
                points="all",
                title="Distribución de Latencia por Estrategia (ms)",
            )
            st.plotly_chart(fig_box, use_container_width=True)
        with c_lat2:
            df_etapas = pd.DataFrame(analisis["por_etapa"])
            if not df_etapas.empty:
                fig_et = px.bar(
                    df_etapas,
                    x="etapa",
                    y=["latencia_media_ms", "latencia_p95_ms"],
                    barmode="group",
                    title="Latencia Media y p95 por Etapa del Ciclo",
                    labels={"value": "ms", "variable": "Estadístico"},
                )
                st.plotly_chart(fig_et, use_container_width=True)

        c_rec1, c_rec2 = st.columns(2)
        with c_rec1:
            fig_ram = px.line(
                df_ev,
                x="orden",
                y="ram_rss_mb",
                markers=True,
                title="Consumo de Memoria RAM del Proceso por Turno (MB)",
                labels={"orden": "Turno", "ram_rss_mb": "RAM RSS (MB)"},
            )
            st.plotly_chart(fig_ram, use_container_width=True)
        with c_rec2:
            df_herr = pd.DataFrame(analisis["por_herramienta"])
            if not df_herr.empty:
                fig_h = px.bar(
                    df_herr,
                    x="latencia_p95_ms",
                    y="herramienta",
                    orientation="h",
                    color="tasa_error_pct",
                    title="Latencia p95 y Tasa de Error por Herramienta",
                    labels={"latencia_p95_ms": "Latencia p95 (ms)", "tasa_error_pct": "% Error"},
                )
                fig_h.update_layout(yaxis={"categoryorder": "total ascending"})
                st.plotly_chart(fig_h, use_container_width=True)

        st.subheader("Desempeño Detallado por Herramienta")
        st.dataframe(pd.DataFrame(analisis["por_herramienta"]), use_container_width=True, hide_index=True)

    # ======================================================= TAB 4: ERRORES Y SEGURIDAD
    with tabs[3]:
        col_s1, col_s2, col_s3 = st.columns(3)
        col_s1.metric("Bloqueos Prompt Injection", res["bloqueos_seguridad"])
        col_s2.metric("PII enmascarado antes del LLM", res["eventos_pii_enmascarados"])
        col_s3.metric("Fugas PII en logs persistidos", analisis["privacidad"]["incidentes_fuga_pii"])

        st.subheader("Cuellos de Botella Identificados")
        if analisis["cuellos_de_botella"]:
            for c in analisis["cuellos_de_botella"]:
                st.warning(f"**{c['componente']}** — {c['impacto']} ({c['motivo']})")
        else:
            st.success("Sin cuellos de botella críticos bajo los umbrales actuales.")

        st.subheader("Registro de Anomalías y Eventos de Seguridad")
        if analisis["anomalias"]:
            st.dataframe(pd.DataFrame(analisis["anomalias"]), use_container_width=True, hide_index=True)
        else:
            st.success("No se detectaron anomalías con los filtros y umbrales actuales.")

    # ======================================================= TAB 5: TRAZAS Y SPANS
    with tabs[4]:
        st.subheader("Inspector de Trazas por Turno (Waterfall)")
        opciones = {
            f"#{i + 1} · {e.get('trace_id', 's/id')} · {e.get('intencion')} ({e.get('estrategia')}) · "
            f"{e.get('latencia_ms', 0)} ms — {str(e.get('consulta', ''))[:55]}": e
            for i, e in enumerate(eventos)
        }
        sel_label = st.selectbox("Selecciona un turno ejecutado", list(opciones.keys()))
        ev_sel = opciones[sel_label]
        tid_sel = ev_sel.get("trace_id")
        spans_turno = [s for s in spans_raw if s.get("trace_id") == tid_sel]

        if spans_turno:
            fig_wf = go.Figure()
            for sp in reversed(spans_turno):
                etiqueta = f"[{sp.get('categoria')}] {sp.get('nombre')}"
                color = COLORES_ESTADO.get(sp.get("estado", "ok"), "#1f77b4")
                fig_wf.add_trace(
                    go.Bar(
                        y=[etiqueta],
                        x=[max(float(sp.get("duracion_ms", 0.0)), 0.5)],
                        base=[float(sp.get("inicio_ms", 0.0))],
                        orientation="h",
                        marker_color=color,
                        name=sp.get("estado", "ok"),
                        hovertemplate=(
                            f"<b>{etiqueta}</b><br>"
                            f"Inicio: {sp.get('inicio_ms')} ms<br>"
                            f"Duración: {sp.get('duracion_ms')} ms<br>"
                            f"Estado: {sp.get('estado')}<extra></extra>"
                        ),
                        showlegend=False,
                    )
                )
            fig_wf.update_layout(
                title=f"Cascada de Spans — Trace {tid_sel}",
                xaxis_title="Tiempo desde el inicio del turno (ms)",
                barmode="overlay",
                height=max(260, 42 * len(spans_turno)),
            )
            st.plotly_chart(fig_wf, use_container_width=True)
            st.dataframe(pd.DataFrame(spans_turno), use_container_width=True, hide_index=True)
        else:
            st.info("Este evento no posee spans detallados asociados.")

        with st.expander("Ver evento JSON completo (enmascarado sin PII)"):
            st.json(ev_sel)

    # ======================================================= TAB 6: RECOMENDACIONES
    with tabs[5]:
        st.subheader("Recomendaciones Fundamentadas en Métricas (IE5, IE7)")
        for idx, rec in enumerate(analisis["recomendaciones"], 1):
            st.markdown(f"**{idx}.** {rec}")

        st.divider()
        st.subheader("Criterios de Seguridad, Ética y Sostenibilidad en Producción (IE8)")
        st.markdown(
            """
| Dimensión | Control implementado | Evidencia observable |
|---|---|---|
| **Privacidad (Ley 19.628 / 21.719)** | Enmascaramiento determinista de RUT y correo antes del LLM y logs; botón *Olvidar mis datos*. | `0` fugas PII verificadas en `logs/agente.jsonl` y conteo de eventos enmascarados. |
| **Seguridad (OWASP LLM)** | Detección determinista de *prompt injection* y casos sensibles antes del Manager. | Trazas con estrategia `bloqueada`, 0 llamadas a herramientas ni al LLM en ataques. |
| **Confiabilidad / Cero alucinación** | Citas obligatorias `[n]` armadas por código y derivación humana con ticket ante baja evidencia. | Tasa de respuestas con fuentes y auditoría de derivaciones. |
| **Sostenibilidad y costo** | Modo local con reglas/extractivo, ventana de memoria acotada (`k=4`) y caché de embeddings. | Llamadas LLM = `0` en modo local y límite de `MAX_ITERACIONES=8` / `MAX_REPLANES=3`. |
"""
        )


if __name__ == "__main__":
    render_dashboard(configurar_pagina=True)
