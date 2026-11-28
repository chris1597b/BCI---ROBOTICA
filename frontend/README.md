# Simulador BCI

Panel React + Canvas 2D del prototipo. La lógica BCI permanece en el backend; el frontend visualiza snapshots y envía solicitudes de armado/parada.

El modo **Conectar banda Bluetooth** es un monitor de adquisición directa con Web Serial. Lee paquetes ThinkGear binarios del puerto Bluetooth SPP o serie seleccionado por el usuario, valida checksum y muestra únicamente RAW reciente. Este modo no arma el control ni envía comandos al dispositivo. El emparejamiento con Windows y el puerto correcto deben existir; una conexión Bluetooth del sistema no garantiza que el navegador reciba datos. Se recomienda Chrome actualizado y `localhost` o HTTPS. El modo **Conectar backend** sigue usando ThinkGear Connector por TCP/WebSocket.

### Entrenamiento etiquetado

Con la banda conectada y calidad `0`, la tarjeta **Juego de atención EEG** ofrece seis ciclos de 20 s de reposo, 20 s de conteo visual y una respuesta sin límite de tiempo. Durante el bloque de atención cuenta estrellas verdes sin hacer clic. Durante el reposo observa las mismas figuras sin contarlas.

Al terminar el juego, el navegador envía las muestras y las respuestas en JSON al backend local. Si detienes el juego antes o pierdes la señal, se guardan las muestras recibidas como sesión parcial. **Sessions** muestra el registro guardado en SQLite y **EEG Analysis** permite consultar las ventanas que procesó EEGProc. **Blink Lab** guarda los ensayos revisados al finalizar y etiqueta las sesiones de demo como sintéticas. Si el servidor no confirma el envío, conserva la pestaña abierta y pulsa **Reintentar envío**. La descarga de CSV es opcional.

Cada fila corresponde a una muestra RAW y contiene `sample_index`, tiempo de recepción, fase, ciclo, señal, última calidad y eSense recientes, presencia de objetivo y resultado del conteo. Las respuestas se excluyen del RAW guardado. La etiqueta `focus` indica la tarea asignada, no una medida independiente de tu concentración. Los ciclos 5 y 6 se reservan para evaluar un umbral que se elija con los ciclos 1 a 4. Consulta [el protocolo](../docs/training-protocol.md).

## Desarrollo

```powershell
cd frontend
npm install
npm run dev
```

Vite usa un proxy hacia `127.0.0.1:8000` para `/api` y `/ws`. El modo **Demo** funciona sin backend y produce datos sintéticos claramente identificados.

## Contrato

- `GET /api/status`: snapshot JSON inicial.
- `POST /api/arm` con `{"armed": true|false}`: arma o desarma; el botón **STOP** envía `false`.
- `WS /ws`: snapshots JSON en tiempo real.
- `blink_event` es un evento transitorio; `event_id` aumenta por evento para aplicar cada giro una sola vez.
- `raw_window` es opcional y contiene las últimas muestras RAW para el gráfico.

El simulador detiene su movimiento ante colisión virtual y desarma el control. En modo en vivo, envía también `POST /api/arm` con `false`. La parada física y sus garantías dependen del backend y del firmware.

```powershell
npm run build
```

El resultado está en `dist/`.
