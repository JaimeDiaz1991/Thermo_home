"use strict";
const $ = (id) => document.getElementById(id);
let pintado = "", conocidos = null, caduca = 0;

const hora = (s) => s ? new Date(s * 1000).toLocaleString("es-ES", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "sin datos";

async function pedir(ruta, cuerpo) {
  const opciones = { signal: AbortSignal.timeout(8000) };
  if (cuerpo) Object.assign(opciones, { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" }, body: JSON.stringify(cuerpo) });
  const r = await fetch("api/accesos" + ruta, opciones);
  if (r.status === 401) location.replace("entrar");
  const datos = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof datos.detail === "string" ? datos.detail : "No se ha podido hacer.");
  return datos;
}

function crear(etiqueta, texto) {
  const e = document.createElement(etiqueta);
  e.textContent = texto; // los nombres los escribe una persona: nunca como HTML
  return e;
}

function cerrarInvitacion() {
  caduca = 0;
  $("invitacion").hidden = true;
  $("formulario").hidden = false;
  $("qr").removeAttribute("src");
}

async function quitar(d) {
  const aviso = d.este ? "Vas a quitar el acceso de ESTE dispositivo. ¿Seguro?" : `¿Quitar el acceso a «${d.nombre}»?`;
  if (!confirm(aviso)) return;
  try {
    await pedir("/quitar", { ident: d.id });
    if (d.este) return location.replace("entrar");
    cerrarInvitacion();
    await refrescar();
    $("mensaje").textContent = `Acceso de «${d.nombre}» quitado.`;
  } catch (e) {
    $("mensaje").textContent = e.message;
  }
}

function pintar(dispositivos) {
  const huella = JSON.stringify(dispositivos);
  if (huella === pintado) return; // no mover el foco sin motivo
  pintado = huella;
  $("lista").replaceChildren(...dispositivos.map((d) => {
    const fila = document.createElement("li"), datos = document.createElement("div");
    const boton = crear("button", "Quitar");
    boton.type = "button";
    boton.setAttribute("aria-label", "Quitar " + d.nombre);
    boton.addEventListener("click", () => quitar(d));
    datos.append(crear("strong", d.nombre + (d.este ? " (este)" : "")),
      crear("p", (d.admin ? "Administrador · " : "") + "Última vez: " + hora(d.ultimo)));
    fila.append(datos, boton);
    return fila;
  }));
}

async function refrescar() {
  const { dispositivos, pendiente } = await pedir("");
  $("pendiente").hidden = !pendiente || !$("invitacion").hidden; // p. ej. tras recargar la página
  $("gestion").hidden = $("invitar").hidden = false;
  pintar(dispositivos);
  const nuevo = conocidos && dispositivos.find((d) => !conocidos.has(d.id));
  conocidos = new Set(dispositivos.map((d) => d.id));
  if (nuevo) {
    cerrarInvitacion();
    $("mensaje").textContent = `«${nuevo.nombre}» ya tiene acceso.`;
  }
}

async function bucle() {
  try {
    await refrescar();
    if ($("mensaje").textContent === "Cargando…") $("mensaje").textContent = "";
  } catch (e) {
    $("mensaje").textContent = e.message;
  }
  setTimeout(bucle, 3000);
}

setInterval(() => {
  if (!caduca) return;
  const s = Math.round((caduca - Date.now()) / 1000);
  if (s > 0) return void ($("resta").textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`);
  cerrarInvitacion();
  $("mensaje").textContent = "La invitación ha caducado.";
}, 1000);

$("formulario").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const i = await pedir("/invitar", { nombre: $("nombre").value, admin: $("admin").checked });
    $("qr").src = i.qr;
    $("huella").textContent = i.huella ?? "no disponible";
    caduca = Date.now() + i.caduca_s * 1000;
    $("resta").textContent = "5:00";
    $("formulario").hidden = true;
    $("invitacion").hidden = false;
    $("pendiente").hidden = true;
    $("formulario").reset();
    $("mensaje").textContent = "Invitación creada.";
  } catch (err) {
    $("mensaje").textContent = err.message;
  }
});

async function anular() {
  try {
    await pedir("/anular", {});
    cerrarInvitacion();
    $("pendiente").hidden = true;
    $("mensaje").textContent = "Invitación anulada.";
  } catch (err) {
    $("mensaje").textContent = err.message;
  }
}
$("anular").addEventListener("click", anular);
$("anular-pendiente").addEventListener("click", anular);

bucle();
