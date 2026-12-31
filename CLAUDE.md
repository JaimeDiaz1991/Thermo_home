# thermo

Explorador local y panel web para un termostato Tuya / Smart Life. Uso y órdenes: `README.md`.

## Módulos

- `thermo_cli.py`: punto de entrada (`escanear`, `leer`, `vigilar`, `web`, `emparejar`...) y bloqueo de escrituras, local y en la nube.
- `panel.py`: servidor del panel web. Muestra lo que escribe `vigilar`; no habla con Tuya ni con el termostato.
- `acceso.py`: emparejado por QR de un solo uso, sesiones revocables y certificado HTTPS propio.
- `historico.py`: histórico y gasto a partir de las capturas; funciones puras, sin red.
- `ahorro.py`: consejos de ahorro y tiempo exterior (Open-Meteo).
- `estatico/`: HTML, JS y CSS del panel, sin CDN.
- `tests/`: pruebas con pytest.

## Cómo pasar los tests

    uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements.txt
    .venv/bin/python -m pytest -q

No necesitan termostato ni credenciales.

## El termostato es de solo lectura

- No se quita ni se rodea el bloqueo de escrituras (`EscrituraBloqueada` en `thermo_cli.py`), ni en local ni en la nube.
- `factory_reset` (DP103) está prohibido: nunca se envía, tampoco como prueba.
- El panel puede guardar datos propios en el Mac (accesos, presencia), pero no manda órdenes al termostato.

## No se versiona

- `secretos/` (clave local y token de la cuenta).
- `capturas/`.
- `*.local.json`.
- `docs/descubrimiento.md`.

No copies su contenido, ni ningún dato doméstico, en código, tests, commits o documentación.
