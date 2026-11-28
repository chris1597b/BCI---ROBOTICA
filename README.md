# Prototipo BCI: NeuroSky → simulador web

Proyecto por fases para adquirir datos de ThinkGear Connector, analizar EEG RAW con EEGProc y probar un motor de comandos BCI en un carro virtual. El carro físico todavía no está conectado. Consulta [arquitectura](docs/architecture.md) y [plan de validación](docs/validation-plan.md).

## Estado comprobado

| Fase | Estado |
| --- | --- |
| Parser ThinkGear, captura y replay | Pruebas unitarias aprobadas; cinco capturas reales de 30 s por TCP completadas |
| Análisis EEGProc 2.0 | Prueba con señal sintética aprobada; datos reales pendientes |
| Motor de decisiones y parada | Pruebas temporizadas aprobadas; control con eSense real pendiente |
| FastAPI HTTP/WebSocket | Smoke demo aprobado; API con fuente ThinkGear real observó `STOP` ante mala señal |
| Simulador React/Canvas 2D | Build, render React en Chrome, revisión desktop/ancho móvil y smoke WS en vivo aprobados; recorrido/colisión pendientes |
| Monitor Web Serial Bluetooth | Banda emparejada con Windows, puerto abierto a 57.600 baudios, RAW real cercano a 503 muestras/s recibidas en navegador, calidad 0 y eSense cambiante; componente variable cercano a 60 Hz pendiente de investigar |
| Entrenamiento personal | Interfaz de seis ciclos reposo/atención con envío automático al backend local y copia CSV opcional; análisis EEGProc por bloques y selección de umbral pendientes de validar con una sesión real etiquetada |
| Arduino/HC-05/motores | Pendiente de validación previa y componentes físicos |

La primera comprobación del puerto `127.0.0.1:13854` falló; después, con ThinkGear Connector activo, `Test-NetConnection` devolvió `True`. El usuario mostró **COM3 USB** en Windows, pero el puerto TCP 13854 no identifica por sí solo qué COM usa el conector. Las tres primeras capturas recibieron RAW con atención siempre `0`; la cuarta sólo recibió `status="scanning"` y calidad `200`, sin RAW ni eSense. El enlace con el casco y el control BCI real siguen sin aprobarse.

## Requisitos

- Windows y Python 3.10+ (recomendado 3.11).
- Node.js 20+ y npm para el frontend.
- Para la fase real: NeuroSky emparejado y ThinkGear Connector abierto en el puerto local 13854.

En PowerShell, desde la raíz del proyecto:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-analysis.txt
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Si `py` no detecta la instalación, crea el entorno con la ruta completa de `python.exe`. En este equipo existe en `C:\Users\chris\AppData\Local\Programs\Python\Python311\python.exe`.

## Probar cada fase sin hardware

### 0–3. Contrato, parser, EEGProc y decisiones

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts\replay_eeg.py data\fixtures\demo.jsonl --arm --no-wait
```

La prueba EEGProc genera una señal senoidal sintética y comprueba que se escriben `filtered.csv`, `bandpowers.csv`, `entropy.csv` y `metadata.json`. El replay permite ver transiciones de comando sin casco. Los umbrales de atención son 70 para avanzar y 50 para parar; el primer parpadeo espera 500 ms antes de producir `LEFT`, y dos dentro de esa ventana producen `RIGHT`. El motor arranca desarmado, exige calidad/atención recientes y pone `STOP` si faltan o caducan.

### 4. Backend demo

En una terminal:

```powershell
.\.venv\Scripts\python.exe -m backend.bci.api --source demo --port 8000
```

En otra:

```powershell
.\.venv\Scripts\python.exe scripts\smoke_api.py --port 8000
```

La prueba verifica `GET /api/status`, `POST /api/arm` y `/ws`, incluido `STOP` al desarmar. El backend escucha sólo en `127.0.0.1`.

### 5. Simulador web

```powershell
cd frontend
npm ci
npm run build
```

Con el backend y el build en ejecución, abre `http://127.0.0.1:8000` en el navegador. También puedes ejecutar `npm run dev` y abrir la dirección que imprime Vite; su proxy apunta al backend local. La página comienza en una demo manual que usa datos sintéticos. Pulsa **Conectar backend** para probar el flujo WebSocket del motor Python. El coche se detiene por desarmado, telemetría interrumpida, pérdida de señal o colisión virtual. La demo manual sirve para explorar la interfaz; las pruebas de decisiones usan el motor Python.

En Windows se encontró que `.js` salía como `text/plain` y Chrome no ejecutaba la aplicación; el servidor registra `text/javascript` con `mimetypes.add_type`. Después, Chrome CDP confirmó que React renderiza contenido. Se revisaron [captura desktop](reports/simulador-demo.png) y [captura a ancho móvil](reports/simulador-movil.png), sin desborde horizontal visible. `scripts/browser_smoke.py --live` verificó conexión WebSocket, visualización de `FORWARD` y retorno a `STOP` al desarmar con el backend demo. Estas pruebas no evaluaron conducción por el circuito, colisiones ni uso por personas.

## Fase 1 real: captura NeuroSky

Con ThinkGear Connector y el casco encendidos:

```powershell
Test-NetConnection 127.0.0.1 -Port 13854
.\.venv\Scripts\python.exe scripts\capture_eeg.py --duration 30
.\.venv\Scripts\python.exe scripts\summarize_capture.py data\raw\TU_SESION.jsonl
```

Cada captura produce un CSV (`sample_index,received_monotonic,Fp1`), un JSONL de paquetes y metadatos en `data/raw/`. El resumen muestra conteos de campos, calidad, atención, parpadeos y `status`. Comprueba también `raw_sample_count`, `invalid_packets` y `error` en los metadatos. `blinkStrength` puede no estar presente según el modelo/configuración; no se debe inventar ese evento. Los tiempos `received_monotonic` son de llegada TCP y **no** son tiempos exactos de muestreo.

| Captura real | Paquetes / RAW | Calidad (`poorSignalLevel`) | Atención / parpadeos |
| --- | ---: | --- | --- |
| [16:10 UTC](data/raw/20261126T161012557319Z.metadata.json) | 14.350 / 14.321 | `200`: 29 de 29 | `0`: 28 de 28; 0 eventos `blinkStrength` |
| [16:12 UTC, casco colocado](data/raw/20261126T161240391172Z.metadata.json) | 14.415 / 14.386 | `200`: 1, `26`: 3, `51`: 14, `80`: 11 | `0`: 28 de 28; 0 eventos `blinkStrength` |
| [16:45 UTC, contactos reajustados](data/raw/20261126T164534864261Z.metadata.json) | 14.329 / 14.302 | `26`: 13, `55`: 12 | `0`: 25 de 25; 0 eventos `blinkStrength` |
| [17:11 UTC, nuevo ajuste](data/raw/20261126T171147128385Z.metadata.json) | 53 / 0 | `200`: 53 de 53; `status="scanning"`: 53 de 53 | Sin eSense ni `blinkStrength` |
| [17:14 UTC, nueva comprobación](data/raw/20261126T171446250624Z.metadata.json) | 54 / 0 | `200`: 54 de 54; `status="scanning"`: 54 de 54 | Sin eSense ni `blinkStrength` |

Las sesiones terminaron sin error de captura TCP. El cuarto intento muestra que ThinkGear permanece buscando el dispositivo: `scanning` en 53 de 53 paquetes. Las tres sesiones previas tampoco alcanzaron calidad `0`; su atención `0` no sirve para controlar el carro. La frecuencia de muestreo `fs` no se obtiene del número de puerto COM ni de las llegadas TCP. Una consulta anterior a la API mostró `blink_strength=37` como último valor retenido; no fue un parpadeo voluntario etiquetado ni calibrado.

Para abrir el servidor con casco real:

```powershell
.\.venv\Scripts\python.exe -m backend.bci.api --source thinkgear --port 8000
```

El servidor se reconecta si pierde ThinkGear y vuelve desarmado. En una prueba local con fuente ThinkGear real y API en el puerto web `8001`, al armar el **simulador virtual** se observó `connected=true`, `signal_quality=200`, `attention=0`, `command="STOP"`, `safety_stop=true` y `reason="poor_signal"`. Esto confirma la parada lógica para esa lectura; no valida conducción con el casco ni habilita un actuador físico.

## Fase 2 real: análisis de una captura

Después de confirmar la frecuencia nominal del modelo y obtener una captura con contacto y eSense válidos:

```powershell
.\.venv\Scripts\python.exe scripts\analyze_eeg.py data\raw\TU_SESION.csv --sample-rate 512 --output-dir data\processed
```

`512` es **sólo un ejemplo**. El programa exige la frecuencia explícita, al menos cuatro segundos de muestras y continuidad del índice. EEGProc analiza ventanas offline; sus resultados no intervienen en `STOP`.

## Seguridad y pendientes

El simulador y el futuro vehículo comparten el vocabulario `STOP`, `FORWARD`, `LEFT`, `RIGHT`; sólo la salida virtual está implementada. Antes de conectar Arduino se requieren datos etiquetados de usuarios, medición de falsos comandos/latencia, parada de emergencia física, watchdog en firmware y pruebas con ruedas elevadas. Los criterios están en [validation-plan.md](docs/validation-plan.md).

EEGProc 2.0 usa licencia GPL-2.0; hay que revisar sus obligaciones antes de distribuir un producto derivado.
