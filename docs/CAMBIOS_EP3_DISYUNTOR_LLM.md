# Corrección EP3 · Disyuntor (circuit breaker) del LLM remoto

Este documento registra **todos los cambios** hechos al agente para aplicar la corrección derivada del análisis
de observabilidad. Es la única corrección aplicada; el resto del agente no se modificó.

## 1. Hallazgo en los registros

En la corrida de `python scripts/evaluar.py` del 14-11-2026, con un token de GitHub configurado en `.env`, la consola
registró **33 advertencias seguidas** (`evidencia/consola_evaluar_ep1_llm_retirado.txt`):

```
[WARN] Error invocando LLM remoto (Unexpected response type from OpenAI-compatible endpoint.
Expected a dict or openai.BaseModel, got str: 'OK\r\n'). Usando generador local.
```

- **Causa:** GitHub retiró GitHub Models el 30-07-2026. Desde entonces su endpoint responde HTTP 200 con el texto
  «OK» a cualquier solicitud, con token o sin él. Como no es un error HTTP, nada lo detecta antes de procesar la
  respuesta.
- **Comportamiento observado:** cada llamada al LLM fallaba, el sistema usaba el respaldo local y, en la consulta
  siguiente, **volvía a llamar al LLM caído**. Nunca aprendía que el servicio estaba caído.
- **Impacto medido:** la latencia media de la evaluación subió de **67 ms** (sin token) a **823 ms** (con token):
  más de 12 veces más lenta, sin ningún beneficio, porque la respuesta final igual salía del respaldo local.

## 2. Corrección aplicada

Un **disyuntor** (*circuit breaker*), el patrón que en el reporte de observabilidad recomendábamos para fallas
repetidas. Funciona como el automático de la luz:

1. **Cerrado** (normal): el agente usa el LLM.
2. Si una llamada al LLM falla, el disyuntor se **abre**: durante `LLM_ENFRIAMIENTO_SEG` segundos (300 por defecto)
   el agente **no llama al LLM** y usa directamente su respaldo local (planificación por reglas y RAG extractivo).
3. Cuando termina el enfriamiento, vuelve a intentarlo una vez. Si funciona, el disyuntor se **cierra**; si falla,
   se abre otra vez.

El disyuntor protege los tres lugares donde el agente usa el LLM: el **planificador** del Manager, el agente
**ReAct** y el **generador** del RAG.

## 3. Archivos modificados

| Archivo | Cambio | Por qué |
|---|---|---|
| `src/config.py` | Nuevas variables `LLM_DISYUNTOR` (1 = activo) y `LLM_ENFRIAMIENTO_SEG` (300). | Poder configurarlo desde `.env` y desactivarlo para medir el «antes». |
| `src/llm.py` | Nueva clase `DisyuntorLLM` y su instancia global `DISYUNTOR` (métodos `disponible`, `registrar_fallo`, `registrar_exito`, `reiniciar`). | Es el disyuntor. |
| `src/llm.py` | `ContadorLLM` ahora cuenta también `errores` (callback `on_llm_error`) y `fallbacks` (usos del respaldo local). | Para observar las fallas del LLM en la telemetría. |
| `src/llm.py` | `crear_generador()`: si el disyuntor está abierto usa directo el respaldo; si la llamada falla, registra el fallo y abre el disyuntor; si funciona, lo cierra. | Protege el generador del RAG. |
| `src/agente.py` | Antes de usar el agente ReAct y el planificador LLM, el Manager consulta `DISYUNTOR.disponible()`. Si está abierto, deja una decisión en la traza («disyuntor abierto») y usa reglas. | Protege el planificador y ReAct. |
| `src/agente.py` | Cuando el planificador o ReAct fallan, se registra el fallo en el disyuntor y se cuenta el respaldo. | Abre el disyuntor al primer fallo. |
| `src/agente.py` | Cada turno calcula `llm_errores`, `llm_fallbacks` y `llm_disponible`, y `_registrar` los escribe en `logs/agente.jsonl`. | Telemetría de la corrección. |
| `src/modelos.py` | `RespuestaAgente` tiene tres campos nuevos: `llm_errores`, `llm_fallbacks`, `llm_disponible`. | Llevan esos datos de cada turno. |
| `src/observabilidad.py` | `analizar_observabilidad()` suma `llm_errores_total` y `llm_fallbacks_total` al resumen y crea una anomalía `llm_error` (severidad alta) en cada turno con errores del LLM. | Que el análisis de logs detecte la falla automáticamente. |
| `scripts/evaluar_observabilidad.py` | Opciones nuevas: `--falla-llm` (inyecta un LLM que falla igual que GitHub Models, con 400 ms de demora configurable con `--demora-llm-ms`) y `--sin-disyuntor` (desactiva la corrección). Los reportes se guardan con sufijo (`_falla_llm`, `_sin_disyuntor`) y muestran errores y respaldos del LLM. | Medir el antes y el después con los mismos escenarios. |
| `tests/conftest.py` | Fixture que reinicia el disyuntor antes y después de cada prueba. | El disyuntor es global: una prueba no debe afectar a otra. |
| `tests/test_disyuntor.py` | 6 pruebas nuevas (ver sección 5). | Verificar la corrección. |
| `evidencia/consola_evaluar_ep1_llm_retirado.txt` | Salida de consola del 14-11-2026. | Evidencia del hallazgo. |
| `.env.example`, `README.md` | Documentación de las variables y de la corrección. | — |

No se modificaron el dashboard, los escenarios, las herramientas, la memoria ni los guardrails.

## 4. Cómo medir el antes y el después

```powershell
venv\Scripts\activate
python scripts/evaluar_observabilidad.py --falla-llm --sin-disyuntor   # ANTES: sin la corrección
python scripts/evaluar_observabilidad.py --falla-llm                   # DESPUÉS: con la corrección
python scripts/evaluar_observabilidad.py --limpiar-logs                # corrida normal: deja los logs del dashboard limpios
```

Se generan:

- `evaluacion/reporte_observabilidad_real_local_falla_llm_sin_disyuntor.json` y su análisis en `evidencia/`
- `evaluacion/reporte_observabilidad_real_local_falla_llm.json` y su análisis en `evidencia/`

Los dos usan los mismos escenarios (15 funcionales y 9 de variabilidad). Se comparan: **errores del LLM remoto**,
**respuestas con respaldo local**, **latencia p50 / p95** y **precisión**. La última corrida (`--limpiar-logs`)
deja en `logs/` solo una ejecución normal, para que el dashboard no mezcle las corridas con fallas inyectadas.

### Verificación previa (modo simulado)

Antes de entregarlo, la corrección se verificó en modo simulado (`--simulado`), con el LLM caído inyectado:

| Métrica | Sin disyuntor (antes) | Con disyuntor (después) |
|---|---|---|
| Errores del LLM remoto | 19 | 1 |
| Respuestas con respaldo local | 19 | 1 |
| Latencia p95 por turno | 402 ms | 1 ms |
| Precisión funcional | 21/21 (100 %) | 21/21 (100 %) |
| Precisión bajo variabilidad | 40/40 (100 %) | 40/40 (100 %) |

La precisión no cambia porque, en los dos casos, la respuesta final sale del respaldo local: la corrección elimina
la **espera inútil**, no cambia lo que responde el agente. Los resultados del informe deben ser los de la corrida
real (`real_local`).

## 5. Pruebas

`tests/test_disyuntor.py`:

| Prueba | Qué verifica |
|---|---|
| `test_se_abre_tras_un_fallo_y_se_cierra_al_terminar_el_enfriamiento` | El ciclo cerrado → abierto → cerrado. |
| `test_un_exito_cierra_el_disyuntor` | Una llamada exitosa cierra el disyuntor. |
| `test_desactivado_no_bloquea_nunca` | Con `LLM_DISYUNTOR=0` se comporta como antes. |
| `test_con_el_llm_caido_solo_se_llama_una_vez` | Con 3 consultas y el LLM caído, el LLM se llama 1 vez (no 3); el trámite se resuelve igual y la traza registra «disyuntor abierto». |
| `test_sin_disyuntor_se_insiste_en_cada_consulta` | Sin la corrección, el LLM caído se llama en las 3 consultas (reproduce el hallazgo). |
| `test_el_contador_registra_los_respaldos` | La telemetría cuenta cada uso del respaldo local. |

Ejecutar todo: `pytest -v`.

## 6. Configuración

| Variable (`.env`) | Valor por defecto | Efecto |
|---|---|---|
| `LLM_DISYUNTOR` | `1` | `0` desactiva la corrección (solo para medir el «antes»). |
| `LLM_ENFRIAMIENTO_SEG` | `300` | Segundos que el agente deja de llamar al LLM tras un fallo. |

## 7. Limitaciones

- El disyuntor se abre con **un** fallo. Para un proveedor que falla de forma intermitente convendría abrirlo
  tras varios fallos seguidos (por ejemplo, 3 en un minuto).
- El estado vive en memoria del proceso: si la app se reinicia, el disyuntor parte cerrado y vuelve a probar una vez.
- Con varias instancias del agente (escalamiento horizontal), cada una tendría su propio disyuntor; en producción
  el estado se compartiría, por ejemplo, en Redis.
- Mientras GitHub Models siga retirado, lo recomendable es dejar `GITHUB_TOKEN` vacío o cambiar a otro proveedor
  compatible con OpenAI (`LLM_BASE_URL`, `LLM_MODEL`).
