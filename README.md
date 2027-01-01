# thermo: explorador local de solo lectura

    uv venv --python 3.12 .venv && uv pip install --python .venv/bin/python -r requirements.txt
    .venv/bin/python thermo_cli.py escanear        # sin credenciales
    .venv/bin/python thermo_cli.py credenciales    # interactivo: QR de Smart Life
    .venv/bin/python thermo_cli.py ficha           # lo que declara el fabricante
    .venv/bin/python thermo_cli.py leer            # protocolo y datapoints locales
    .venv/bin/python thermo_cli.py escuchar-nube --ip IP_DEL_TERMOSTATO  # eventos por la nube, guiado
    .venv/bin/python thermo_cli.py escuchar        # eventos y marcas de tus acciones
    .venv/bin/python thermo_cli.py correlacionar capturas/X.jsonl

Escucha continua (guarda en este equipo un token de toda la cuenta):

    .venv/bin/python thermo_cli.py vincular           # una vez, con QR
    .venv/bin/python thermo_cli.py servicio instalar  # arranca `vigilar` y lo mantiene
    .venv/bin/python thermo_cli.py servicio quitar
    .venv/bin/python thermo_cli.py desvincular        # cierra la sesión y borra el token

Los cambios quedan en `capturas/vigilancia-AAAAMMDD.jsonl`. Con el Mac dormido no se escucha: el servicio lo mantiene despierto solo mientras está enchufado
(con batería o con la tapa cerrada se sigue durmiendo).

Panel web (solo lectura, sin CDN):

    .venv/bin/python thermo_cli.py web           # datos reales, los que recoge `vigilar`
    .venv/bin/python thermo_cli.py web --demo    # datos inventados

Tras actualizar el código, repite `servicio instalar` para que `vigilar` lo use. El panel escucha en
todas las interfaces: en una wifi que no sea la tuya, no lo arranques o usa `--solo-local`.

Gasto: copia `tarifa.ejemplo.json` a `tarifa.local.json` (no se versiona) con tus precios. La estimación
supone `kw_demanda` kW mientras el termostato pide calor. Con dos lecturas del contador separadas al menos
un día (`thermo_cli.py lectura 3900.5`) calcula el consumo real y ajusta esa potencia; incluye agua caliente.

Ahorro: `thermo_cli.py ubicacion "Municipio"` activa el tiempo exterior (Open-Meteo, gratis; solo se le
envía el nombre del municipio y sus coordenadas). El botón «en casa / fuera» escribe en
`capturas/presencia.jsonl`; no toca el termostato.

Acceso: la web va por HTTPS y solo entran los móviles emparejados.

    .venv/bin/python thermo_cli.py emparejar   # QR de un solo uso, 5 minutos
    .venv/bin/python thermo_cli.py revocar     # retira el acceso a todos

El certificado es propio, así que el navegador avisa la primera vez. Acéptalo solo en tu wifi y, si
quieres estar seguro, compara la huella SHA-256 con la que imprime `web`. El QR usa el nombre del Mac en la wifi (`<nombre>.local`), así que un cambio de IP no obliga a emparejar
de nuevo. Si un móvil no entiende direcciones `.local`, se puede entrar por la IP, emparejándolo aparte.

Desde la web, un móvil administrador abre «Accesos» para ver quién entra, invitar con un QR de un solo uso
y quitar accesos. Lo emparejado desde el Mac es administrador; los invitados solo lo son si se marca (pueden ver el panel
y marcar «estoy en casa/fuera»). El acceso dura 180 días; el de un administrador se renueva al usarlo.
El Mac hace falta para el primer emparejado o si se pierden todos los móviles administradores.

`secretos/`, `capturas/` y `*.local.json` no se versionan. `secretos/dispositivo.json` contiene la clave local en
claro y `secretos/sesion.json` el token de la cuenta, ambos con permisos 600. Las órdenes de escritura se rechazan antes de llegar a la red.

## Desarrollo

Ejecuta `.venv/bin/python -m pytest -q`. Las pruebas funcionan sin termostato ni credenciales.
El informe de descubrimiento de la instalación se conserva localmente en `docs/descubrimiento.md`.
