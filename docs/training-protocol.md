# Protocolo piloto de calibración de atención

## Propósito y límite de la etiqueta

La interfaz asigna tareas de **atención** y **reposo**, captura EEG RAW y métricas ThinkGear con sus tiempos y envía la sesión al backend local al finalizar. EEGProc analiza las muestras etiquetadas y **Sessions** muestra el resultado. La exportación CSV es opcional. `phase=focus` significa «bloque en que se pidió concentrarse», no una medición independiente del estado mental. El resultado del juego (aciertos de conteo) ayuda a comprobar si se siguió la instrucción. Se calibra primero un umbral personal para el **simulador**; EEGProc extrae características del RAW, pero no entrena por sí solo un clasificador ni demuestra que el umbral generalice. Los valores eSense son relativos y `0` indica que el algoritmo no pudo estimarlos con fiabilidad. [NeuroSky: eSense y calidad](https://developer.neurosky.com/docs/doku.php?id=thinkgear_communications_protocol).

## Sesión piloto en la laptop

1. Conectar la banda por Web Serial, confirmar aumento de paquetes válidos y RAW, calidad de contacto `0`, y dejar el control desarmado. Anotar si la laptop usa batería/cargador, colocación de electrodo y referencia, iluminación, movimiento y versión del navegador. No abrir BrainZen ni ThinkGear Connector sobre el mismo puerto.
2. La interfaz ejecuta **seis ciclos de orden fijo**, cada uno `rest` 20 s → `focus` 20 s → `response` hasta introducir la respuesta. Son 12 bloques y cuatro minutos de señal etiquetada más el tiempo de respuesta. Este orden fijo es una limitación del piloto: fase y posición temporal quedan asociadas; no atribuir cualquier diferencia automáticamente a concentración. El contrabalanceo y la aleatorización quedan para una versión posterior.
3. El juego presenta estrellas verdes y rombos azules que cambian una vez por segundo en ambas fases. En `focus`, contar mentalmente las estrellas verdes; en `rest`, mirar las figuras sin contarlas. No hacer clic ni hablar durante los bloques. Tras `focus`, escribir el conteo; la interfaz lo compara con el número real y pasa al siguiente ciclo. Los datos de `response` se etiquetan como fase aparte y deben excluirse al comparar `rest` con `focus`.
4. El CSV actual registra **una fila por muestra RAW recibida** con estas columnas, en este orden: `sample_index,elapsed_ms,received_at_iso,Fp1,phase,cycle,signal_quality,attention,meditation,target_present,target_count,response_count,answer_correct`. `elapsed_ms` y `received_at_iso` reflejan recepción en el navegador, no el reloj del sensor. Calidad, atención y meditación son el **último valor conocido** repetido en filas RAW hasta que llega una actualización; el CSV aún no incluye edad de métricas, identificador de sesión, eventos separados, estadísticas de checksum ni tasa nominal. `target_count`, `response_count` y `answer_correct` se rellenan retrospectivamente en filas `focus` al responder. [NeuroSky: cadencia de métricas y RAW](https://developer.neurosky.com/docs/doku.php?id=thinkgear_communications_protocol).

Esta sesión corta solo sirve para comprobar captura, limpieza y separabilidad inicial. Repetir otra sesión en condiciones diferentes antes de afirmar que el umbral funciona de forma estable.

## Puertas de calidad antes del análisis

- La interfaz detiene la sesión si pierde la señal o la calidad de contacto; envía automáticamente la captura parcial cuando hay muestras y permite descargar una copia. En el análisis, comparar muestras por ciclo/fase y revisar saltos de `elapsed_ms`, pero un `sample_index` consecutivo solo enumera muestras **recibidas** y no prueba que el radio nunca perdió datos. Las estadísticas de checksum se ven en el monitor, pero aún no acompañan al CSV; anotar su valor inicial/final manualmente si se necesitan para este piloto.
- Excluir de la calibración ventanas con `signal_quality>0` bajo el criterio estricto inicial o `attention=0` cuando se use eSense. Como el CSV aún no guarda la edad de la última métrica, un valor repetido no prueba que la calidad o eSense se hayan actualizado dentro de esa ventana. La adición de edades/tiempos propios de métricas es una mejora necesaria antes de validar seguridad de control.
- Marcar saturación, cambios bruscos y exceso de energía en torno a 60 Hz; movimiento y parpadeos requieren una anotación manual externa, pues el CSV piloto no los registra. No elegir un límite espectral después de mirar los bloques reservados para prueba. Investigar primero alimentación, cables y filtro configurable del modelo concreto; no aplicar a ciegas la configuración de MindWave Mobile 2 a esta placa no identificada.
- Excluir del ajuste los primeros dos segundos de cada bloque para reducir transiciones tras la instrucción. Guardar en el informe de análisis el motivo y número de ventanas excluidas por clase; si una clase pierde mucho más dato, repetir la sesión.

## Análisis y selección del umbral

1. Verificar la tasa nominal real del módulo y revisar `elapsed_ms` antes de asignar un eje temporal al RAW. Procesar por grupo `(cycle, phase)`, sin filtrar a través de límites entre `focus`, `rest` y `response`; excluir `response`. EEGProc proporciona `bandpass_filter`, `psd_bandpowers` y `shannons_entropy`; el adaptador existente usa ventanas de cuatro segundos con 50 % de solape. La unión de cada ventana con `cycle` y `phase`, el informe de exclusiones y la aceptación del CSV de entrenamiento requieren el script de análisis específico de esta fase. [EEGProc: featurización](https://github.com/EEGo-UNC/EEGProc#featurization).
2. Comparar dos líneas base: (a) mediana/percentil de `attention` eSense válida por ventana; (b) un clasificador sencillo con pocas características EEGProc predefinidas, por ejemplo potencia alfa, beta, theta y entropía. EEGProc prepara las características; la selección/ajuste del clasificador es una etapa aparte. No usar una red profunda con este piloto pequeño.
3. Mantener **bloques completos** juntos al dividir datos. En el piloto, explorar/calibrar con los ciclos 1–4 y reservar los ciclos 5–6 completos para una comprobación inicial sin reajustar. Ventanas solapadas de un mismo bloque nunca se separan entre ajuste y prueba. Dado el orden fijo `rest→focus`, la deriva temporal sigue siendo un factor de confusión; repetir en otra sesión con orden contrabalanceado antes de considerar el umbral validado.
4. Seleccionar `T_on > T_off` con prioridad a evitar avances falsos en reposo; exigir atención válida sostenida durante al menos 1 segundo antes de `FORWARD`, usar `T_off` para volver a `STOP`, y conservar `STOP` por señal mala, dato vencido o pérdida del enlace. Los giros por parpadeo se calibran aparte con ensayos etiquetados; no derivarlos de los bloques de atención. Ningún ajuste se aplica automáticamente al vehículo físico.

Informar por clase el número de bloques/ventanas usables, matriz de confusión, sensibilidad, especificidad, exactitud equilibrada, **activaciones falsas por minuto de reposo**, demora hasta `FORWARD` y hasta `STOP`, y proporción de tiempo descartado. Reportar también la distribución de `attention` y de las características EEGProc por ciclo/fase, no solo un promedio global. Los ciclos reservados de este piloto aportan solo 40 segundos de reposo y dan una estimación muy incierta de falsas activaciones; ampliar la duración de prueba antes de aceptar control real.

## Criterio de avance por fases

| Fase | Evidencia requerida |
| --- | --- |
| Captura | CSV RAW con las 13 columnas indicadas, seis ciclos completos, conteos del juego; puerto estable y control desarmado. Los eventos separados y edades de métricas aún no están implementados. |
| Limpieza | Informe reproducible de ventanas excluidas, 60 Hz y continuidad; frecuencia de muestreo declarada/contrastada. |
| Calibración | Umbrales y permanencia elegidos solo con datos de ajuste, guardados con versión y sesión. |
| Validación | Resultados en bloques reservados y una sesión posterior, incluyendo falsas activaciones y latencias. |
| Simulador | Aplicar umbrales únicamente al vehículo virtual con parada por pérdida de señal; probar reposo, atención y fallos. |
| Vehículo físico | Solo tras validación independiente, watchdog de firmware y parada de emergencia física. |

Los criterios numéricos definitivos de aceptación se fijarán antes de abrir el conjunto de prueba extendido. Este protocolo es de ingeniería experimental y no diagnostica estados clínicos.
