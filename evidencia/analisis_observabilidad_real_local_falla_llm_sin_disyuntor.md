# Reporte de Observabilidad del Agente (real_local)

Fecha de ejecución: **2026-12-04**

## 1. Métricas de Precisión, Consistencia y Errores (IE1)
- Precisión funcional (15 escenarios multi-turno): **21/21 (100.0%)**
- Precisión bajo variabilidad de datos: **40/40 (100.0%)**
- Consistencia de estrategia ante variaciones: **100.0%**
- Estabilidad léxica entre variantes/repeticiones: **95.78%**
- Tasa de error en herramientas: **2.65%** (4/151)
- Tasa de replanificación: **39.34%** (24 turnos)
- Tasa de respuestas con fuentes: **73.77%**

## 2. Métricas de Latencia y Uso de Recursos (IE2)
- Turnos registrados en logs: **61**
- Latencia media: **224.15 ms** · p50: **136.0 ms** · p95: **500.0 ms** · máx: **643.0 ms**
- Memoria RAM media: **1643.88 MB** · pico: **1869.38 MB**
- CPU medio del proceso: **37.72%**
- Llamadas al LLM: **19** (media **0.31** / turno) · tokens estimados: **9976**
- Errores del LLM remoto: **19** · respuestas con respaldo local: **19** · disyuntor del LLM: **desactivado** · *LLM caído inyectado*

## 3. Cuellos de Botella y Anomalías Detectadas (IE3)
- **Etapa: planificacion**: 56.8% del tiempo de etapas (media 133.62 ms, p95 401.05 ms) — Concentra la mayor proporción de latencia por turno.
- **Herramienta: buscar_normativa**: p95 88.19 ms · máx 158.21 ms — Herramienta con mayor cola de latencia (búsqueda vectorial / I/O).
- **Fallas en buscar_normativa**: 4/59 fallas (6.78%) — Supera el umbral tolerado de error y activa reintentos/replanificación.
- Anomalías totales registradas: **32**
  - `[ALTA]` (llm_error): 1 error(es) del LLM remoto; se usó el respaldo local (1 vez/veces)
  - `[ALTA]` (llm_error): 1 error(es) del LLM remoto; se usó el respaldo local (1 vez/veces)
  - `[ALTA]` (llm_error): 1 error(es) del LLM remoto; se usó el respaldo local (1 vez/veces)
  - `[ALTA]` (llm_error): 1 error(es) del LLM remoto; se usó el respaldo local (1 vez/veces)
  - `[ALTA]` (llm_error): 1 error(es) del LLM remoto; se usó el respaldo local (1 vez/veces)
  - `[ALTA]` (llm_error): 1 error(es) del LLM remoto; se usó el respaldo local (1 vez/veces)
  - `[ALTA]` (llm_error): 1 error(es) del LLM remoto; se usó el respaldo local (1 vez/veces)
  - `[ALTA]` (llm_error): 1 error(es) del LLM remoto; se usó el respaldo local (1 vez/veces)

## 4. Auditoría de Seguridad y Privacidad (IE8)
- Bloqueos por *prompt injection*: **4**
- Eventos con datos personales enmascarados antes del agente/logs: **7**
- Cumplimiento PII en `logs/agente.jsonl`: **100.0%** (0 fugas detectadas)

## 5. Recomendaciones de Optimización (IE5, IE7)
- Se observó un 2.65% de error en herramientas: agregar backoff exponencial corto y circuit breaker antes de escalar a derivación.
- La tasa de replanificación alcanzó 39.34%: validar fechas y requisitos previos antes de construir planes completos de inscripción.
- El pico de memoria del proceso llegó a 1869.38 MB por el modelo local de embeddings: desacoplar el servicio de embeddings/ChromaDB en un microservicio independiente para escalar horizontalmente.
- Auditoría de privacidad limpia (0 fugas de RUT/correo en logs): mantener el enmascaramiento determinista previo al registro y sumar rotación automática/retención limitada de logs en producción.
