# thermo: explorador local de solo lectura

    uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements.txt
    .venv/bin/python thermo_cli.py escanear        # sin credenciales
    .venv/bin/python thermo_cli.py credenciales    # interactivo: QR de Smart Life
    .venv/bin/python thermo_cli.py ficha           # lo que declara el fabricante
    .venv/bin/python thermo_cli.py leer            # protocolo y datapoints locales
    .venv/bin/python thermo_cli.py escuchar-nube --ip IP_DEL_TERMOSTATO  # eventos por la nube, guiado
    .venv/bin/python thermo_cli.py escuchar        # eventos y marcas de tus acciones
    .venv/bin/python thermo_cli.py correlacionar capturas/X.jsonl
    .venv/bin/python thermo_cli.py web --demo    # dashboard sintético, sin red externa
    .venv/bin/python thermo_cli.py web           # capturas locales de vigilancia

Escucha continua (guarda en este equipo un token de toda la cuenta):

    .venv/bin/python thermo_cli.py vincular           # una vez, con QR
    .venv/bin/python thermo_cli.py servicio instalar  # arranca `vigilar` y lo mantiene
    .venv/bin/python thermo_cli.py servicio quitar
    .venv/bin/python thermo_cli.py desvincular        # cierra la sesión y borra el token

Los cambios quedan en `capturas/vigilancia-AAAAMMDD.jsonl`. Con el Mac dormido no se escucha.

El dashboard POC se abre en `http://127.0.0.1:8000` por defecto. Para mostrarlo en la
red local, inicia explícitamente `.venv/bin/python thermo_cli.py web --host 0.0.0.0`.
El modo real lee la captura `vigilancia-*.jsonl` modificada más recientemente del directorio
`capturas` (o de la ruta indicada con `--capturas`). No se conecta a Tuya. La demanda `heating` /
`stop` representa lo que solicita el termostato y no confirma que el quemador esté activo.

`secretos/` y `capturas/` no se versionan. `secretos/dispositivo.json` contiene la clave local en
claro y `secretos/sesion.json` el token de la cuenta, ambos con permisos 600. Las órdenes de escritura se rechazan antes de llegar a la red.

## Desarrollo

Ejecuta `.venv/bin/python -m pytest -q`. Las pruebas funcionan sin termostato ni credenciales.
El informe de descubrimiento de la instalación se conserva localmente en `docs/descubrimiento.md`.
