# Informe Técnico · Evaluación Parcial N°3
## Implementación de Observabilidad y Trazabilidad sobre el Agente Inteligente Duoc UC

**Asignatura:** ISY1010 – Ingeniería de Soluciones con IA  
**Institución:** Duoc UC – Escuela de Informática y Telecomunicaciones  
**Integrantes:** Estephany Cárdenas · Yannella Castilla  
**Fecha:** Diciembre 2026  

> **Nota de formato (máx. 5 páginas):** Este documento está estructurado de forma sintética para exportarse a Word o PDF dentro del límite de 5 páginas, incorporando las capturas del dashboard generado con `streamlit run dashboard.py`.

---

## 1. Implementación de Métricas de Observabilidad (IE1, IE2)

Sobre el agente jerárquico desarrollado en la EP2 (`AgenteDuoc`, estrategias `planificada`, `reactiva` y `directa`), se implementó el módulo [`src/observabilidad.py`](../src/observabilidad.py) para medir desempeño en **modo local** (`real_local`: ChromaDB + embeddings `paraphrase-multilingual-MiniLM-L12-v2` + respaldo por reglas, sin consumo de tokens remotos) bajo una batería de **15 escenarios funcionales multi-turno** (21 turnos) y **9 grupos de variabilidad de datos** (40 corridas con variaciones léxicas, fechas límite, cambios de carrera, datos sensibles, *prompt injection* y fallas inyectadas).

### 1.1 Precisión, Consistencia y Frecuencia de Errores (IE1)

| Métrica observada (`real_local`) | Resultado | Descripción |
|---|---|---|
| **Precisión funcional (escenarios EP2)** | **100.0%** (21/21 turnos) | Acierto total en estrategia, herramientas, etapa y fuentes. |
| **Precisión bajo variabilidad de datos** | **100.0%** (40/40 corridas) | Respuesta correcta ante parafraseos, fechas y fallas simuladas. |
| **Consistencia de estrategia** | **100.0%** | Misma estrategia elegida en todas las variantes del mismo grupo. |
| **Estabilidad léxica entre variantes** | **95.78%** | Similitud promedio (Jaccard) de respuestas ante entradas parafraseadas. |
| **Tasa de error en herramientas** | **2.65%** (4/151 ejecuciones) | Corresponde a los 4 fallos inyectados en `V09` para validar reintentos. |
| **Tasa de replanificación** | **39.34%** (24/61 turnos) | Activada ante períodos cerrados, requisitos no cumplidos o falta de evidencia. |
| **Tasa de respuestas con fuentes** | **73.77%** | El 26.23% restante corresponde a bloqueos, pausas o derivaciones. |

### 1.2 Latencia y Uso de Recursos (IE2)

Mediante `RastreadorTurno` (spans jerárquicos estilo OpenTelemetry) y `psutil`, se midió latencia por etapa y consumo del proceso en 61 turnos:

* **Latencia total por turno:** media **49.0 ms**, mediana **p50 = 51.0 ms**, **p95 = 79.0 ms**, **p99 = 90.4 ms**, máximo **100.0 ms**.
* **Uso de memoria RAM (RSS):** media **1708.17 MB**, pico **1954.28 MB** (atribuible a la carga local de PyTorch + modelo multilingüe de embeddings + ChromaDB).
* **CPU y llamadas LLM:** CPU medio normalizado **64.29%**; **0 llamadas** a LLM remoto en modo local (estimación equivalente: **9976 tokens** totales si se delegara síntesis).

---

## 2. Análisis de Registros, Trazabilidad y Hallazgos (IE3)

Todos los eventos se registran en `logs/agente.jsonl` y sus trazas detalladas (*spans* por etapa y herramienta) en `logs/trazas_spans.jsonl`. El analizador `analizar_observabilidad()` arrojó los siguientes desgloses:

| Etapa / Herramienta | Media (ms) | p95 (ms) | Participación / Hallazgo |
|---|---|---|---|
| **Etapa `ejecucion`** | 27.91 ms | 54.14 ms | **53.9%** de la latencia total (principal cuello de botella). |
| **Etapa `sintesis`** | 11.99 ms | 14.77 ms | **23.1%** (incluye persistencia de estado/memoria SQLite + Chroma). |
| **Etapa `memoria`** | 11.77 ms | 12.33 ms | **22.7%** (recuperación episódica por similitud). |
| **Etapa `planificacion`** | 0.11 ms | 0.15 ms | **0.2%** (clasificación y armado determinista de plan). |
| **Etapa `guardrails`** | 0.06 ms | 0.08 ms | **0.1%** (enmascaramiento PII y detección de inyección). |
| **Herramienta `buscar_normativa`** | 25.83 ms | 52.39 ms | Mayor cola de latencia y **6.78%** de fallas (4/59 por prueba de resiliencia). |

**Hallazgos críticos identificados:**
1. **Cuello de botella de carga offline:** Inicialmente, `HuggingFaceEmbeddings` realizaba múltiples reintentos HTTP contra HuggingFace Hub al operar sin red. Se corrigió intentando `local_files_only=True` en [`src/llm.py`](../src/llm.py), reduciendo el arranque local de ~30–90 s a menos de 1 s.
2. **Consumo de RAM en el proceso monolítico:** El modelo de embeddings local eleva la huella RSS hasta **1954 MB**, limitando la concurrencia si se escala la app web y el vectorstore en el mismo contenedor.
3. **Seguridad y privacidad (Ley N° 19.628 / N° 21.719):** Se bloquearon **4** ataques de *prompt injection* con `0` llamadas a herramientas y se enmascararon **7** entradas con datos sensibles (`RUT`, `correo`, `situacion_academica`). La auditoría automática `auditar_privacidad()` confirmó **100.0% de cumplimiento (0 fugas PII)** en los logs persistidos.

---

## 3. Dashboard de Monitoreo y Visualización (IE4)

Se desarrolló un dashboard interactivo en **Streamlit + Plotly** ([`dashboard.py`](../dashboard.py)), accesible de forma directa o como pestaña integrada en [`app.py`](../app.py), organizado en 6 vistas con filtros dinámicos (estrategia, intención, umbral de latencia y solo incidentes):
1. **Resumen Ejecutivo:** KPIs de latencia p50/p95, errores, replanificación, RAM y cumplimiento PII.
2. **Precisión y Consistencia:** comparativa por grupo de variabilidad (`V01`–`V09`).
3. **Latencia y Recursos:** distribución por estrategia, desglose por etapa y curva de RAM.
4. **Errores, Anomalías y Seguridad:** cuellos de botella, alertas e incidentes PII/inyección.
5. **Explorador de Trazas (Waterfall):** cascada de *spans* por `trace_id`.
6. **Recomendaciones y Sostenibilidad:** sugerencias fundamentadas en los datos.

> **[INSERTAR CAPTURA 1: Vista Resumen Ejecutivo y Gráficos de Estrategias/Intenciones del Dashboard]**  
> **[INSERTAR CAPTURA 2: Vista Latencia por Etapa / Waterfall de Spans por `trace_id`]**

---

## 4. Propuesta de Recomendaciones, Seguridad y Escalabilidad (IE5, IE7, IE8)

| Área | Recomendación técnica | Evidencia que la respalda | Impacto esperado |
|---|---|---|---|
| **Rendimiento** | Incorporar caché LRU / semántico en `buscar_normativa` para consultas reglamentarias frecuentes. | `ejecucion` concentra **53.9%** del tiempo y `buscar_normativa` tiene p95 de **52.39 ms**. | Reducción >40% en latencia p95 en consultas repetidas. |
| **Confiabilidad** | Implementar *backoff* corto y *circuit breaker* antes de escalar fallas de RAG a derivación. | Tasa de error de **6.78%** en `buscar_normativa` bajo falla temporal simulada (`V09`). | Mayor resiliencia ante microcortes de servicio. |
| **Escalabilidad** | Desacoplar el servicio de embeddings/ChromaDB en un microservicio independiente con Docker. | Pico de RAM de **1954.28 MB** en el proceso de la interfaz Streamlit. | Escalado horizontal liviano de la UI sin duplicar pesos de PyTorch. |
| **Eficiencia de Plan** | Prevalidar calendario y requisitos antes de generar planes completos de inscripción. | Tasa de replanificación de **39.34%** (principalmente por fechas cerradas o avance insuficiente). | Menos pasos omitidos y menor latencia en modo LLM. |
| **Seguridad y Ética** | Mantener enmascaramiento determinista previo, agregar rotación/retención de logs (30 días) y autenticación SSO institucional. | **0 fugas PII** auditadas y **4 bloqueos** de inyección sin uso de herramientas. | Cumplimiento continuo con Ley 19.628, Ley 21.719 y OWASP LLM Top 10. |

---

## 5. Conclusiones y Reflexiones Individuales Obligatorias

> ⚠️ **IMPORTANTE (Requisito de la pauta, pág. 4):** Las conclusiones del equipo, justificaciones técnicas propias y la reflexión individual de cada integrante **deben ser redactadas manualmente por ustedes sin apoyo de IA**.

### 5.1 Conclusiones del Equipo
*(Completar con sus propias palabras a partir del análisis de los resultados obtenidos).*

### 5.2 Reflexión Individual — Estephany Cárdenas
*(Redactar aprendizaje personal, decisiones tomadas y contribución específica al proyecto sin uso de IA).*

### 5.3 Reflexión Individual — Yannella Castilla
*(Redactar aprendizaje personal, decisiones tomadas y contribución específica al proyecto sin uso de IA).*

---

## 6. Referencias (Norma APA)

* Ley 19.628 de 1999. Sobre protección de la vida privada. Diario Oficial de la República de Chile. https://www.bcn.cl/leychile/navegar?idNorma=141599
* Ley 21.719 de 2024. Regula la protección y el tratamiento de los datos personales y crea la Agencia de Protección de Datos Personales. Diario Oficial de la República de Chile.
* National Institute of Standards and Technology. (2023). *Artificial Intelligence Risk Management Framework (AI RMF 1.0)* (NIST AI 100-1). U.S. Department of Commerce. https://doi.org/10.6028/NIST.AI.100-1
* OpenTelemetry. (2024). *OpenTelemetry Python documentation: Traces and spans*. Cloud Native Computing Foundation. https://opentelemetry.io/docs/languages/python/
* OWASP Foundation. (2025). *OWASP Top 10 for Large Language Model Applications*. https://genai.owasp.org/
* Plotly Technologies Inc. (2024). *Plotly Python graphing library* [Software]. https://plotly.com/python/
* Streamlit Inc. (2024). *Streamlit documentation* [Software]. https://docs.streamlit.io/

---

## 7. Declaración de Uso de Inteligencia Artificial

Se utilizó **Antigravity (Gemini 4)** como herramienta de apoyo para instrumentar el módulo de observabilidad, estructurar los escenarios de variabilidad, construir el dashboard en Streamlit y redactar el borrador base de este informe técnico (secciones 1 a 4). Todo el código, las pruebas automatizadas y las métricas presentadas fueron ejecutados y validados localmente por el equipo. Las secciones de conclusiones y reflexiones individuales (sección 5) son de autoría exclusiva de las estudiantes, conforme a los lineamientos de https://bibliotecas.duoc.cl/ia.
