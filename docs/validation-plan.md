# Plan de integración y validación por fases

Una fase puede tener su software probado y su integración real pendiente. Las pruebas con datos sintéticos acreditan comportamiento del código, no precisión BCI ni seguridad del carro. La arquitectura y el contrato actuales están en [architecture.md](architecture.md).

| Fase | Puerta de salida | Evidencia actual | Estado |
| --- | --- | --- | --- |
| 0. Contrato y fuente reproducible | El parser acepta paquetes ThinkGear fragmentados, bytes iniciales no JSON y autorización; replay reproduce transiciones sin casco. | Pruebas de `ThinkGearDecoder`, `ThinkGearClient`, captura CSV/JSONL y replay aprobadas. Existe fixture `data/fixtures/demo.jsonl`. | Software aprobado |
| 1. Adquisición NeuroSky | Puerto 13854 accesible; captura de 30 s con calidad, atención y RAW; contacto/eSense válidos y `blinkStrength` observados antes de aprobar control real. | Tres capturas iniciales recibieron RAW pero atención `0` y calidad mayor que `0`; la cuarta recibió sólo `scanning`, calidad `200` y ningún RAW. | Transporte TCP probado; enlace con casco y señal útil pendientes |
| 2. Análisis EEGProc | CSV válido, frecuencia nominal confirmada externamente y al menos 4 s; se crean filtrado, bandas, entropía y metadatos; se revisan segmentos discontinuos. | Smoke EEGProc con señal sintética de un canal aprobado en `.venv`. Hay CSV reales, pero `fs` no se ha confirmado ni se ha validado su análisis. | Software aprobado; análisis real pendiente |
| 3. Decisiones BCI | `STOP` seguro, histéresis, parpadeos simple/doble sin doble ejecución y caducidad reproducibles; umbrales calibrados antes de uso real. | Siete pruebas unitarias del motor aprobadas con tiempo controlado. | Lógica sintética aprobada; calibración pendiente |
| 4. Backend HTTP/WS | Estado y armado por HTTP, telemetría WS y `STOP` al desarmar; con fuente real, mala señal impide movimiento. | `scripts/smoke_api.py` pasó con fuente `demo`. Con fuente ThinkGear en puerto web `8001`, armado virtual y calidad `200` produjeron `STOP`, `safety_stop=true`, razón `poor_signal`. | Demo y parada ante mala señal real observadas; conducción real pendiente |
| 5. Simulador 2D | Interfaz muestra origen demo/en vivo, movimiento y giro correctos, parada por telemetría vencida y colisión; recorrido observado en navegador. | `npm run build` pasó; Chrome CDP confirmó DOM React; capturas desktop/ancho móvil revisadas sin desborde horizontal visible; `browser_smoke.py --live` verificó WS, `FORWARD` y `STOP` con backend demo. | Render y flujo básico aprobados; recorrido, colisión y usuarios pendientes |
| 6. Validación humana | Ensayos etiquetados, métricas por usuario, falsos comandos y latencias medidas con datos reales; umbrales fijados con conjunto separado. | Hay cuatro capturas técnicas reales, pero no ensayos de comandos etiquetados ni mediciones de precisión/latencia. | Pendiente |
| 7. Carro físico | Firmware con watchdog, parada de emergencia y límites de velocidad; prueba con ruedas elevadas, luego entorno despejado; desconexión del host detiene motores. | No hay enlace ni firmware funcional integrado. | Pendiente |

## Cómo repetir lo comprobado

Desde la raíz del proyecto en PowerShell:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts\replay_eeg.py data\fixtures\demo.jsonl --arm --no-wait
```

La primera orden ejecutó **20 pruebas aprobadas** en el entorno `.venv`, incluida la prueba de EEGProc con señal sintética. EEGProc 2.0 emite por error una advertencia de referencia promedio para un canal incluso con `reref=False`; el adaptador filtra únicamente esa advertencia conocida. Las pruebas de análisis también pasaron tratando las demás advertencias de ejecución como errores. Con el Python del sistema, donde EEGProc no está instalado, la prueba opcional se omite; por ello se usa `.venv` para la puerta de análisis.

Para repetir la prueba HTTP/WS, iniciar primero el servidor y luego ejecutar el smoke desde otra terminal:

```powershell
.\.venv\Scripts\python.exe -m backend.bci.api --source demo --port 8000
.\.venv\Scripts\python.exe scripts\smoke_api.py --port 8000
```

El smoke comprueba `GET /api/status`, `POST /api/arm`, mensajes `/ws` y `STOP` tras desarmar. No es una medición de latencia ni una prueba de dispositivo real. Para comprobar la compilación del frontend:

```powershell
cd frontend
npm run build
```

En Windows, el servidor llegó a servir archivos `.js` como `text/plain`; se corrigió registrando `text/javascript` con `mimetypes.add_type`, y Chrome CDP confirmó el DOM de React. Se revisaron [desktop](../reports/simulador-demo.png) y [ancho móvil](../reports/simulador-movil.png) sin desborde horizontal visible. Con el servidor demo en ejecución, una pestaña en `http://127.0.0.1:8000/` y Chrome CDP disponible en el puerto 9223, `scripts/browser_smoke.py --live` verificó conexión WebSocket, `FORWARD` y `STOP` al desarmar. No cubre movimiento por la pista, choque, watchdog de telemetría ni pruebas con usuarios.

## Puerta de adquisición real

Con el NeuroSky conectado y ThinkGear Connector abierto:

```powershell
Test-NetConnection 127.0.0.1 -Port 13854
.\.venv\Scripts\python.exe scripts\capture_eeg.py --duration 30
.\.venv\Scripts\python.exe scripts\summarize_capture.py data\raw\TU_SESION.jsonl
```

Cada sesión genera CSV `sample_index,received_monotonic,Fp1`, JSONL de paquetes y `*.metadata.json` en `data/raw/`. El resumen muestra la presencia y distribución de `poorSignalLevel`, `attention`, `blinkStrength` y `status`. Inspeccionar también `error`, `raw_sample_count`, `invalid_packets` y `raw_samples_per_second_estimate` en metadatos. Guardar evidencia de consola, metadatos y condiciones de uso antes de aprobar la señal para control.

| Captura verificada | Paquetes / RAW | Calidad | Atención / parpadeos | Estado |
| --- | ---: | --- | --- | --- |
| [Primera, 16:10 UTC](../data/raw/20261126T161012557319Z.metadata.json) | 14.350 / 14.321 | `200`: 29 de 29 | `0`: 28 de 28; 0 eventos `blinkStrength` | Transporte sí; contacto no |
| [Segunda, 16:12 UTC, casco colocado](../data/raw/20261126T161240391172Z.metadata.json) | 14.415 / 14.386 | `200`: 1, `26`: 3, `51`: 14, `80`: 11 | `0`: 28 de 28; 0 eventos `blinkStrength` | Transporte sí; contacto/eSense no |
| [Tercera, 16:45 UTC, contactos reajustados](../data/raw/20261126T164534864261Z.metadata.json) | 14.329 / 14.302 | `26`: 13, `55`: 12 | `0`: 25 de 25; 0 eventos `blinkStrength` | Transporte sí; eSense no |
| [Cuarta, 17:11 UTC, nuevo ajuste](../data/raw/20261126T171147128385Z.metadata.json) | 53 / 0 | `200`: 53 de 53 | Sin eSense ni `blinkStrength`; `scanning`: 53 de 53 | ThinkGear busca dispositivo; enlace perdido |
| [Quinta, 17:14 UTC, nueva comprobación](../data/raw/20261126T171446250624Z.metadata.json) | 54 / 0 | `200`: 54 de 54 | Sin eSense ni `blinkStrength`; `scanning`: 54 de 54 | ThinkGear sigue buscando dispositivo |

Las dos primeras empezaron con `status="scanning"` y tuvieron un JSON inválido cada una; la tercera tuvo dos JSON inválidos. Todas terminaron sin error de captura. Tras reajustar contactos, la calidad quedó en `26`–`55`, sin llegar a `0`, que es el límite actual de `DecisionEngine`. `attention=0` no equivale a atención baja válida. En la API ThinkGear real, con armado sólo virtual y servidor web en `8001`, se observó `connected=true`, `signal_quality=200`, `attention=0`, `command="STOP"`, `safety_stop=true` y `reason="poor_signal"`. Una consulta posterior a `/api/status` mostró `blink_strength=37` retenido, lo que impide concluir que el evento sea absolutamente indisponible; ese valor no está etiquetado ni calibrado. No hubo actuador físico conectado.

El índice CSV se asigna a cada muestra **recibida**, por lo que su continuidad no prueba que el sensor no perdió muestras antes del socket. `received_monotonic` registra llegada TCP y tampoco equivale al tiempo de muestreo del dispositivo. La frecuencia `fs` no se obtiene del número de puerto COM ni de la tasa de llegada TCP: confirmar el modelo/configuración o medir con una referencia independiente antes del análisis. `--sample-rate 512` es un ejemplo, no un valor validado para este casco. El usuario mostró COM3 USB en Windows; el puerto TCP 13854 no identifica por sí mismo ese COM.

## Casos de control y seguridad

| Caso | Resultado requerido | Evidencia actual |
| --- | --- | --- |
| Inicio o desarmado | `STOP` | Unitario y smoke demo |
| Atención ≥70 con calidad 0 y datos recientes | `FORWARD` | Unitario y smoke demo |
| Atención ≤50 | `STOP` | Unitario |
| Atención entre 50 y 70 | Histéresis sin cambio espurio | Unitario |
| Atención 0, señal mala o métrica vencida | `STOP` y razón explícita | Unitario |
| Un parpadeo | Espera de 0,5 s, un `LEFT` acotado | Unitario/replay |
| Dos parpadeos dentro de la ventana | Un `RIGHT`, sin `LEFT` previo | Unitario |
| Mala señal ThinkGear real | Backend armado virtualmente conserva `STOP` | Observado en API real con calidad `200`, atención `0`; no prueba conducción ni actuadores |
| Pérdida de ThinkGear | Backend se desarma y vuelve a `STOP` | Implementado; prueba de desconexión real pendiente |
| WebSocket, `FORWARD` y `STOP` en la UI | La interfaz refleja comandos del backend demo | Browser smoke `--live` aprobado |
| Pérdida de WebSocket o colisión virtual | Simulador se detiene; colisión solicita desarmar backend | Implementado; prueba específica de watchdog y colisión pendiente |
| Corte de energía/enlace hacia motores | Motores se detienen por watchdog independiente | Firmware y prueba pendientes |

## Protocolo experimental pendiente

El texto inicial propone 30 ensayos por comando y usuario, precisión ≥80 % en atención, detección de parpadeo simple y doble ≥90 %, latencia total ≤3 s y parada en todas las desconexiones simuladas. Son metas de ingeniería tentativas. Antes de declarar cumplimiento se debe especificar qué cuenta como intención y acierto, número de usuarios, condiciones de reposo y tareas, y separar calibración de evaluación.

Medir por usuario y comando matriz de confusión, falsos comandos por minuto en reposo, tiempo desde recepción del evento hasta comando y movimiento visible/físico (mediana y percentil 95), tiempo hasta `STOP` por señal mala/desconexión/caducidad, calidad de contacto y cumplimiento del circuito. El parpadeo simple incorpora la espera de 0,5 s; los parpadeos naturales deben medirse como posibles falsos positivos. Para el carro físico, medir también parada del watchdog sin backend, parada de emergencia y límites de velocidad.

Ningún resultado de precisión, latencia del NeuroSky o seguridad del vehículo físico se ha obtenido todavía. [NeuroSky: protocolo de socket](https://developer.neurosky.com/docs/doku.php?id=thinkgear_socket_protocol), [NeuroSky: calidad y eSense](https://developer.neurosky.com/docs/doku.php?id=thinkgear_communications_protocol), [EEGProc: ventanas y funciones](https://github.com/EEGo-UNC/EEGProc#featurization).

## Ruta móvil y despliegue (propuesta, 26 de noviembre de 2026)

La captura de BrainZen en Android muestra valores de atención (63), meditación (50), bandas espectrales y una onda. Esto confirma recepción en esa aplicación durante la captura, pero no identifica el modelo exacto, el perfil Bluetooth usado, la tasa de muestras RAW ni el formato de los paquetes. El nombre visible `HR-SOC2492` tampoco basta para identificar el protocolo.

1. **Identificar el equipo y el transporte.** Las fotos del 26 de noviembre muestran una placa EEG con un módulo de radio marcado `hc01.com`, no una referencia legible de MindWave Mobile 2. La marca identifica al fabricante del módulo; existen módulos similares Bluetooth clásico, BLE y de doble modo. Por ello aún no se puede seleccionar Web Bluetooth ni asumir un perfil SPP. Fotografiar la referencia del módulo sin modificar la placa, o inspeccionar sus servicios anunciados con una aplicación de escaneo BLE. Cerrar BrainZen antes de intentar una segunda conexión. [HC: catálogo de módulos](https://www.hc01.com/downloads/HC-02%20english%20datasheet.pdf).
2. **Prueba de navegador móvil.** Si el casco anuncia un servicio GATT accesible, probar desde Chrome Android y HTTPS con un botón de selección del dispositivo, enumerar servicios/características y confirmar notificaciones reales. Antes de integrar un decodificador, verificar UUID, formato, muestras RAW, calidad y eSense. Web Bluetooth requiere contexto seguro y gesto del usuario; no da acceso al perfil SPP. [Chrome: Web Bluetooth](https://developer.chrome.com/docs/capabilities/bluetooth/).
3. **Ruta SPP.** Probar Web Serial con RFCOMM/SPP desde Chrome de escritorio y, más adelante, Chrome Android 138 o posterior, siempre con HTTPS o localhost y selección explícita del dispositivo. Si el puerto no aparece o no entrega paquetes ThinkGear válidos, usar una pasarela nativa o conectar el casco a un PC mediante ThinkGear y consultar la web desde el teléfono. [Chrome: serial por Bluetooth](https://developer.chrome.com/blog/serial-over-bluetooth/), [Chrome 138: RFCOMM en Android](https://developer.chrome.com/release-notes/138/).
4. **Validar el monitor EEG.** La web ya tiene un gráfico RAW para la fuente ThinkGear, pero la prueba móvil debe demostrar muestras consecutivas reales, indicador de enlace y calidad, eSense, pausas y reconexión. Mantener el control desarmado durante adquisición. Registrar duración, muestras/segundo, huecos, pérdidas de enlace y capturas de pantalla.
5. **Publicar después de la prueba de adquisición.** Crear un repositorio GitHub sin `data/raw`, `.venv`, `node_modules` ni artefactos de compilación. Publicar el frontend en Vercel bajo HTTPS. Si se necesita una pasarela o sincronización remota, diseñar autenticación y estado persistente por separado. Vercel Functions ya admiten WebSockets, pero el despliegue no obtiene acceso al Bluetooth del teléfono ni al ThinkGear local por sí solo. [Vercel: WebSockets](https://vercel.com/changelog/websocket-support-is-now-generally-available).

### Diagnóstico USB / Bluetooth, 26 de noviembre de 2026

El usuario observó repetidamente que, al insertar el USB, Windows crea COM3 y se apaga una luz azul de la placa; al retirar el USB, la luz vuelve a encenderse y BrainZen en Android había mostrado datos válidos por Bluetooth. El identificador de COM3 observado antes fue `USB\VID_0483&PID_5740`, asociado a un puerto serie virtual STM32, no una prueba de que el USB sea un adaptador de radio Bluetooth. [ST: identificador VCP](https://www.st.com/resource/en/user_manual/um3019-getting-started-with-the-stm32cube-function-pack-for-iot-tracker-node-with-bluetooth-low-energy-lora-nfc-connectivity-gnss-and-sensors-stmicroelectronics.pdf).

La correlación entre insertar USB y apagarse la luz requiere una prueba de modo/alimentación y del flujo de COM3. El LED no se debe interpretar como diagnóstico único de fallo de radio; la interferencia de USB 3.0 a 2,4 GHz es posible, pero tampoco está probada en este montaje. [USB-IF: interferencia](https://www.usb.org/document-library/usb-30-radio-frequency-interference-impact-24-ghz-wireless-devices).

Prueba A/B sin cambiar firmware ni cableado: con USB retirado, cerrar BrainZen, anotar estado del LED y descubrimiento Bluetooth en Windows; con USB conectado, anotar COM3/identificador, LED y descubrimiento, y comprobar si COM3 emite bytes EEG en modo sólo lectura. Repetir separando físicamente el USB de la radio o usando otro puerto/cable. Si COM3 entrega datos válidos, priorizar una ruta USB al backend y ver la web desde el móvil como cliente; si sólo funciona Bluetooth, determinar primero si es BLE o SPP. No enviar comandos AT ni modificar la placa durante este diagnóstico.

### Prueba directa desde el navegador de la laptop

Después de que el usuario emparejó la banda con Windows sin USB, se agregó un modo de diagnóstico Web Serial. El botón **Conectar banda Bluetooth** abre el selector de puertos del navegador; no envía comandos al casco y mantiene el control desarmado. La página muestra bytes recibidos, paquetes ThinkGear binarios válidos, muestras RAW recientes, calidad, atención y meditación. El decodificador valida sincronización y checksum. Si el puerto se abre pero no llegan paquetes válidos, falta verificar el perfil/baud/formato real del módulo. El build frontend y las pruebas del decodificador pasaron; luego el usuario seleccionó la banda y empezó la prueba real.

**Resultado observado después de seleccionar el puerto:** el monitor Web Serial quedó abierto a 57.600 baudios, recibió paquetes ThinkGear válidos y mostró una onda RAW reciente, calidad de contacto `0`, atención y meditación cambiantes. El control siguió desarmado (`STOP`). En una ventana de 10,423 s, los paquetes válidos pasaron de 37.054 a 42.307, las muestras RAW de 36.982 a 42.225 y los bytes de 298.456 a 340.760: unas 503 muestras RAW/s observadas, sin paquetes con checksum inválido. En otra ventana de 20,509 s, RAW pasó de 67.989 a 78.296: unas 503 muestras/s, también con cero inválidos. Estas tasas son de recepción en navegador y no sustituyen una medición de reloj del sensor; son coherentes con los 512 Hz nominales descritos por NeuroSky para el ASIC ThinkGear. [NeuroSky: RAW y calidad](https://developer.neurosky.com/docs/doku.php?id=thinkgear_communications_protocol).

Se examinó la polilínea de 256 puntos que dibuja la página (unos 0,5 s si la tasa nominal es 512 Hz). Una ventana mostró un máximo espectral cerca de 60 Hz que concentró aproximadamente el 67 % de la energía de los bins analizados; otra mostró cerca del 13 %. Esto indica un componente de 60 Hz variable y requiere controlar posible ruido eléctrico o configuración del filtro antes de interpretar la forma como EEG limpio. No se guardó un registro RAW de esta sesión ni se validó aún la precisión de atención, parpadeos o comandos. El indicador de calidad `0` informa contacto según ThinkGear, pero no excluye un artefacto espectral. La configuración de filtro 50/60 Hz documentada por NeuroSky aplica a su tutorial MindWave Mobile 2; no se ha confirmado que esta banda exponga esa configuración. [NeuroSky: filtro en tutorial](https://store.neurosky.com/products/mindwave-mobile-tutorial).

