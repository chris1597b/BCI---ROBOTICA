# Arquitectura del prototipo BCI

## Alcance y estado comprobado

El proyecto tiene un backend Python, una interfaz React con simulador 2D, adquisición directa Bluetooth por Web Serial, captura etiquetada para entrenamiento y análisis EEGProc diferido. El flujo sintético tiene pruebas automatizadas. Después de cinco capturas previas por ThinkGear Connector con contacto deficiente o `scanning`, el navegador de la laptop recibió RAW y eSense reales por Web Serial con calidad `0`. Aún faltan sesiones etiquetadas completas, validación de umbrales, parpadeos y vehículo físico. Véase [el plan de validación](validation-plan.md) y [el protocolo de entrenamiento](training-protocol.md).

## Componentes y flujo

```mermaid
flowchart LR
  TGC[NeuroSky + ThinkGear Connector] -->|TCP localhost:13854| CLIENT[ThinkGearClient del servidor]
  TGC -->|otra conexión TCP| CAPCLIENT[ThinkGearClient de captura]
  GENERATED[Generador sintético del backend] --> RUNTIME[BCIRuntime]
  CLIENT --> RUNTIME
  RUNTIME --> ENGINE[DecisionEngine: estado, parpadeos y STOP]
  ENGINE --> API[FastAPI: status, arm, WebSocket]
  API --> LIVE[Frontend en vivo + Canvas 2D]
  UI[Controles sintéticos de la página] --> LOCAL[Demo local ilustrativa]
  LOCAL --> CANVAS[Canvas 2D]
  BAND[Banda EEG emparejada] -->|Bluetooth serie, Web Serial| DIRECT[Decodificador binario en navegador]
  DIRECT --> MONITOR[Monitor RAW, calidad y eSense]
  DIRECT --> GAME[Juego reposo/atención]
  GAME --> TRAINCSV[CSV etiquetado local]
  TRAINCSV --> TRAINANALYSIS[EEGProc por bloque + QC]
  TRAINANALYSIS --> CALIB[Umbral eSense exploratorio]
  CAPCLIENT --> CAP[Captura CSV + JSONL]
  CAP --> ANALYSIS[EEGProc offline]
  CAP --> REPLAY[Replay por línea de comandos]
  REPLAY --> CLIENGINE[Otra instancia de DecisionEngine]
  ENGINE -. fase posterior .-> SERIAL[Enlace a Arduino / HC-05]
  SERIAL -.-> FW[Firmware con watchdog y motores]
```

Las líneas hacia el enlace físico representan diseño futuro, no código ya conectado. La captura de sesiones (`scripts/capture_eeg.py`) y el servidor (`backend/bci/api.py`) abren el cliente ThinkGear por separado; hoy no hay una cola de eventos compartida ni análisis EEGProc en tiempo real. El replay (`scripts/replay_eeg.py`) alimenta el motor Python por CLI y no está conectado al WebSocket. La demo de la página tiene reglas locales para explorar controles; al pulsar **Conectar backend**, la interfaz usa los comandos de `DecisionEngine` recibidos por `/ws`.

La ruta Web Serial no pasa por ThinkGear Connector ni por FastAPI: el usuario selecciona el puerto emparejado desde el navegador y el decodificador valida los paquetes binarios. El juego etiqueta bloques de reposo y atención, exporta CSV **local** y mantiene el control desarmado. EEGProc y la calibración corren después por CLI; ningún umbral calculado se instala automáticamente en `DecisionEngine`.

| Componente actual | Contrato y responsabilidad |
| --- | --- |
| `backend/bci/thinkgear.py` | Envía autorización y configuración, recibe paquetes JSON separados por `\r`, tolera fragmentos y bytes no JSON iniciales. Entrega `(received_monotonic, packet)`. |
| `backend/bci/control.py` | `DecisionEngine.ingest(packet, now)`, `tick(now)`, `set_armed(armed, now)` y `snapshot(now)`. Mantiene el estado y decide `STOP`, `FORWARD`, `LEFT` o `RIGHT` sin importar EEGProc ni abrir sockets. |
| `backend/bci/api.py` | `BCIRuntime` elige fuente `demo` o `thinkgear`, guarda las últimas 256 muestras RAW para visualización, sirve HTTP y `/ws`. Reconecta ThinkGear tras error y vuelve desarmado. |
| `scripts/capture_eeg.py` | Guarda RAW en CSV `sample_index,received_monotonic,Fp1`; todos los paquetes se guardan en JSONL con `relative_s`, `received_monotonic` y `packet`, más metadatos de sesión. |
| `backend/bci/analysis.py` | Valida CSV y frecuencia explícita; ejecuta `bandpass_filter`, `psd_bandpowers`, `shannons_entropy` fuera de la ruta de control. |
| `scripts/replay_eeg.py` | Lee JSONL y reproduce transiciones de comando del motor, con opción de armado y de omitir esperas. |
| `frontend/src/App.tsx` y `Simulator.tsx` | Demo manual sintética o modo en vivo por WebSocket. El Canvas mueve el carro virtual con `FORWARD`, aplica giros una vez por `event_id` y se detiene al perder telemetría o colisionar. |
| `frontend/src/thinkgearSerial.ts`, `useSerialMonitor.ts` | Decodifica/valida ThinkGear binario por Web Serial, muestra RAW reciente y eSense. La ruta directa es solo monitor; no arma control. |
| `frontend/src/TrainingGame.tsx`, `trainingRecorder.ts` | Seis ciclos de reposo y conteo visual, etiqueta RAW por bloque y descarga CSV en el navegador. |
| `backend/bci/training_analysis.py`, `scripts/analyze_training.py` | Importa CSV etiquetado, separa ciclos/fases, exige calidad reciente y extrae bandas/entropía con EEGProc; reserva ciclos 5–6 para prueba. |
| `backend/bci/calibration.py`, `scripts/calibrate_attention.py` | Ajuste exploratorio de histéresis eSense en ciclos 1–4 y evaluación en 5–6; informe sin activación automática. |

El cliente ThinkGear se limita a loopback, usa `127.0.0.1:13854`, solicita `{"enableRawOutput":true,"format":"Json"}` y separa paquetes por retorno de carro. La documentación oficial indica que calidad y eSense llegan normalmente a 1 Hz, RAW hasta 512 Hz y parpadeos por evento; ningún campo está garantizado en cada paquete. El cliente contempla autorización y el flujo real produjo paquetes; las capturas no permiten distinguir qué ruta de autorización siguió esa instalación. [Protocolo de socket ThinkGear](https://developer.neurosky.com/docs/doku.php?id=thinkgear_socket_protocol), [guía de conexión](https://developer.neurosky.com/docs/doku.php?id=thinkgear_connector_development_guide).

## Contrato real del motor y la API

`DecisionEngine` consume directamente cada objeto del protocolo, por ejemplo `{"poorSignalLevel":0,"eSense":{"attention":78,"meditation":42}}`, `{"rawEeg":238}` o `{"blinkStrength":135}`. `BCIRuntime` añade `raw_window` y `source_error` al resultado de `snapshot`. `GET /api/status`, `POST /api/arm` y cada mensaje de `/ws` devuelven este mismo objeto:

```json
{
  "connected": true,
  "signal_quality": 0,
  "attention": 78,
  "meditation": 42,
  "blink_strength": null,
  "blink_event": null,
  "event_id": null,
  "command": "FORWARD",
  "safety_stop": false,
  "reason": "active",
  "armed": true,
  "source": "demo",
  "time": 1234.5,
  "raw_window": [12, 14, 11],
  "source_error": null
}
```

`time` es tiempo monotónico del proceso en segundos, no fecha UTC. `source` en la API es `demo` o `thinkgear`; la herramienta CLI de replay usa su propia fuente `replay`. `event_id` identifica cada giro transitorio y puede ser `null` fuera de la ventana del evento. Las mediciones aún no recibidas son `null`. `source_error` puede contener el error más reciente de conexión. **No** existen todavía campos `schema_version`, `sequence` ni `mode` en la API; si se introducen, habrá que actualizar frontend y pruebas conjuntamente.

- `GET /api/status`: devuelve el estado actual.
- `POST /api/arm` con `{"armed":true}` o `{"armed":false}`: cambia el armado y devuelve el estado. Desarmar produce `STOP`.
- `GET /api/health`: informa servicio, fuente y error de fuente.
- `/ws`: publica el estado aproximadamente cada 100 ms; no acepta comandos por WebSocket.

El frontend en vivo aplica una parada local si no recibe telemetría durante un segundo o si se cierra el WebSocket. Ante colisión virtual deja de mover el carro e intenta desarmar el backend mediante HTTP. Esa solicitud no equivale a un sensor de obstáculos del backend ni garantiza parada física.

## Motor de decisiones y seguridad

Los valores predeterminados actuales son atención alta `≥70`, baja `≤50`, calidad máxima `poorSignalLevel=0`, intensidad de parpadeo `≥90`, ventana de doble parpadeo `0,5 s`, antirrebote `0,12 s`, giro `0,4 s` y vencimiento de paquetes/calidad/atención `2,5 s`. Son parámetros experimentales, aún sin calibración con una persona. El primer parpadeo espera el fin de la ventana para producir `LEFT`; dos parpadeos dentro de ella producen sólo `RIGHT`. `STOP` tiene prioridad si falta armado, se pierde la conexión, la calidad es inaceptable, la atención es `0` o hay datos vencidos. Una parada de seguridad borra la solicitud previa de avance; se necesita nueva atención alta válida para reanudar.

`attention=0` significa que NeuroSky no pudo calcular una estimación fiable, y `poorSignalLevel=200` indica ausencia de contacto. El umbral de calidad `0` es deliberadamente estricto para esta prueba y puede requerir calibración posterior. [Protocolo NeuroSky: calidad y eSense](https://developer.neurosky.com/docs/doku.php?id=thinkgear_communications_protocol).

La API de arranque por CLI escucha en `127.0.0.1`; el WebSocket rechaza orígenes no locales cuando se proporciona `Origin`. No hay autenticación HTTP ni autorización para controlar actuadores físicos. No debe exponerse el servidor a una red externa ni conectarse un carro hasta incorporar controles de acceso, parada independiente, límites de velocidad y watchdog de firmware. Estos elementos físicos aún no existen en el proyecto.

## Análisis EEGProc y datos

El CSV conserva índice consecutivo de muestras y hora de **recepción TCP**. Esa hora no es la hora exacta de muestreo. Ni el puerto COM observado en Windows ni la cadencia de llegada TCP dan por sí solos la frecuencia de muestreo `fs`. `scripts/analyze_eeg.py` exige declarar `--sample-rate` según el dispositivo o una medición independiente, rechaza huecos de índice y exige al menos una ventana de cuatro segundos. EEGProc 2.0 filtra un canal con `reref=False`, calcula potencia espectral en ventanas de cuatro segundos con 50 % de solape y entropía, y escribe `filtered.csv`, `bandpowers.csv`, `entropy.csv` y `metadata.json`. Este análisis nunca decide `STOP` ni `FORWARD`. [Funciones EEGProc](https://github.com/EEGo-UNC/EEGProc#featurization), [código de filtrado](https://github.com/EEGo-UNC/EEGProc/blob/main/src/eegproc/preprocessing.py).

EEGProc publica su código bajo GPL-2.0; antes de distribuir un producto basado en él se debe revisar la licencia. [Licencia oficial](https://github.com/EEGo-UNC/EEGProc/blob/main/LICENSE).

## Observaciones del flujo real

El usuario mostró **COM3 USB** en Windows; esa observación no identifica la frecuencia `fs` ni confirma qué COM eligió ThinkGear. El puerto TCP 13854 estuvo accesible en una comprobación posterior. Cuatro capturas de 30 segundos terminaron sin error TCP; la cuarta mostró `scanning` durante toda la sesión:

| Sesión | Paquetes / RAW | Calidad reportada | eSense y parpadeos |
| --- | ---: | --- | --- |
| [16:10 UTC](../data/raw/20261126T161012557319Z.metadata.json) | 14.350 / 14.321 | `200`: 29 de 29 | Atención `0`: 28 de 28; sin `blinkStrength` |
| [16:12 UTC, casco colocado](../data/raw/20261126T161240391172Z.metadata.json) | 14.415 / 14.386 | `200`: 1, `26`: 3, `51`: 14, `80`: 11 | Atención `0`: 28 de 28; sin `blinkStrength` |
| [16:45 UTC, contactos reajustados](../data/raw/20261126T164534864261Z.metadata.json) | 14.329 / 14.302 | `26`: 13, `55`: 12 | Atención `0`: 25 de 25; sin `blinkStrength` |
| [17:11 UTC, nuevo ajuste](../data/raw/20261126T171147128385Z.metadata.json) | 53 / 0 | `200`: 53 de 53 | Sólo `status="scanning"`; sin RAW/eSense |

Las dos primeras capturas registraron un JSON inválido cada una; la tercera, dos; la cuarta, uno. En **estas capturas TCP**, la calidad nunca alcanzó `0`, umbral actual del motor. En las tres capturas con eSense, todas las lecturas de atención fueron `0`; la cuarta no tuvo eSense ni RAW. `scripts/summarize_capture.py data/raw/TU_SESION.jsonl` reproduce los conteos. La tasa de llegada TCP no confirma `fs` ni la integridad de cada muestra del sensor. La prueba posterior por Web Serial sí alcanzó calidad `0`, eSense cambiante y aproximadamente 503 muestras RAW/s recibidas; tuvo un componente variable cercano a 60 Hz que requiere QC antes de calibrar. [Resultado y límites](validation-plan.md#prueba-directa-desde-el-navegador-de-la-laptop).

## Evidencia y límites

| Comprobación | Estado |
| --- | --- |
| Parser, captura/replay, motor y validación de CSV | 20 pruebas `unittest` aprobadas en `.venv`, incluida una ejecución EEGProc con señal sintética. |
| API HTTP y WebSocket | Smoke local en fuente `demo` aprobado, incluido `STOP` al desarmar. |
| Interfaz React/Canvas | `npm run build` aprobado. Evaluación visual y de recorrido con usuarios pendiente. |
| Puerto ThinkGear y captura de paquetes reales | Comprobación TCP posterior positiva; tres capturas con RAW/eSense y una cuarta sólo con `scanning`. |
| Contacto EEG y `blinkStrength` | Web Serial mostró calidad `0` y atención cambiante; parpadeos etiquetados y control real siguen pendientes. |
| API con fuente ThinkGear | En puerto web `8001`, armado **virtual** con `connected=true`, calidad `200`, atención `0` y `STOP` por `poor_signal`. |
| Precisión, latencia real, falsos comandos y carro físico | No medidos ni validados. |

