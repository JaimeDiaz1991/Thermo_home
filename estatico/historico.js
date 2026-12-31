"use strict";
(() => {
const SVG = "http://www.w3.org/2000/svg";
const svg = document.getElementById("grafica");
const texto = (id, t) => { document.getElementById(id).textContent = t; };
const num = (v, d = 1) => v.toLocaleString("es-ES", { minimumFractionDigits: d, maximumFractionDigits: d });
const euros = (v) => v === null ? "sin tarifa" : num(v, 2) + " €";
const duracion = (h) => { if (h === null) return "Sin datos"; const m = Math.round(h * 60); return Math.floor(m / 60) + " h " + String(m % 60).padStart(2, "0") + " min"; };
const fecha = (ms) => new Date(ms).toLocaleString("es-ES", { weekday: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
let horas = 24, datos = null, cursor = null, temporizador;

function nodo(tipo, atributos, contenido) {
  const n = document.createElementNS(SVG, tipo);
  for (const [k, v] of Object.entries(atributos)) n.setAttribute(k, v);
  if (contenido !== undefined) n.textContent = contenido;
  return svg.appendChild(n);
}

// Los valores se mantienen hasta el siguiente dato: la línea es escalonada.
const vigente = (serie, t) => serie.findLast((p) => p[0] <= t)?.[1];

function dibujar() {
  svg.replaceChildren();
  const ancho = svg.clientWidth, alto = svg.clientHeight, izq = 30, abajo = 20, arriba = 6;
  const valores = [...datos.temperatura, ...datos.consigna].map((p) => p[1]);
  if (!valores.length) { nodo("text", { x: ancho / 2, y: alto / 2, "text-anchor": "middle" }, "Todavía no hay datos"); return; }
  const min = Math.floor(Math.min(...valores) - 1), max = Math.ceil(Math.max(...valores) + 1);
  const x = (t) => izq + (t - datos.desde) / (datos.hasta - datos.desde) * (ancho - izq - 4);
  const y = (v) => arriba + (max - v) / (max - min) * (alto - arriba - abajo);
  for (const [a, b] of datos.demanda)
    nodo("rect", { class: "banda", x: x(a), width: Math.max(2, x(b) - x(a)), y: arriba, height: alto - arriba - abajo });
  const paso = Math.max(1, Math.ceil((max - min) / 4));
  for (let v = min; v <= max; v += paso) {
    nodo("line", { class: "rejilla", x1: izq, x2: ancho, y1: y(v), y2: y(v) });
    nodo("text", { x: 0, y: y(v) + 4 }, v + "°");
  }
  const formato = horas > 24 ? { weekday: "short" } : { hour: "2-digit", minute: "2-digit" };
  for (let i = 0; i <= 3; i++) {
    const t = datos.desde + (datos.hasta - datos.desde) * i / 3;
    nodo("text", { x: x(t), y: alto - 4, "text-anchor": i === 0 ? "start" : i === 3 ? "end" : "middle" }, new Date(t).toLocaleString("es-ES", formato));
  }
  for (const [serie, clase] of [[datos.consigna, "cons-linea"], [datos.temperatura, "temp-linea"]]) {
    if (serie.length) nodo("path", { class: clase, d: serie.map(([t, v], i) => i ? `H${x(t)}V${y(v)}` : `M${x(t)},${y(v)}`).join("") });
  }
  if (cursor !== null) {
    nodo("line", { class: "cursor", x1: x(cursor), x2: x(cursor), y1: arriba, y2: alto - abajo });
    const t = vigente(datos.temperatura, cursor), c = vigente(datos.consigna, cursor);
    const calor = datos.demanda.some(([a, b]) => a <= cursor && cursor <= b);
    texto("lectura", `${fecha(cursor)}: ${t === undefined ? "sin dato" : num(t) + " °C"}, consigna ${c === undefined ? "sin dato" : num(c) + " °C"}${calor ? ", pidiendo calor" : ""}`);
  }
}

function tabla(g) {
  const cuerpo = document.getElementById("dias");
  cuerpo.replaceChildren(...g.dias.map((d) => {
    const fila = document.createElement("tr");
    const dia = new Date(d.dia + "T12:00").toLocaleDateString("es-ES", { weekday: "short", day: "numeric" });
    for (const t of [dia + (d.parcial ? " *" : ""), duracion(d.horas), d.kwh === null ? "–" : num(d.kwh), d.horas === null ? "–" : euros(d.euros)]) fila.insertCell().textContent = t;
    return fila;
  }));
  const hoy = g.dias.find((d) => d.dia === new Date().toLocaleDateString("sv-SE"));
  texto("hoy-horas", hoy ? duracion(hoy.horas) : "–");
  texto("hoy-euros", hoy && hoy.horas !== null ? euros(hoy.euros) : "–");
  texto("supuesto", "* Día incompleto. " + (g.calibrada
    ? `Potencia ajustada con tu contador: ${num(g.kw)} kW (incluye agua caliente).`
    : `Estimación: supone ${num(g.kw, 0)} kW de gas mientras pide calor; no es un dato medido de tu caldera.`)
    + (g.fijo_dia ? ` Aparte, el fijo: ${num(g.fijo_dia, 2)} € al día.` : ""));
  texto("referencia", [
    g.contador ? `Contador: ${num(g.contador.kwh)} kWh en ${num(g.contador.dias)} días, ${num(g.contador.euros, 2)} € con el fijo.` : "",
    g.referencia ? `Tu factura (${g.referencia.periodo}): ${g.referencia.kwh_dia} kWh y ${num(g.referencia.eur_dia, 2)} € al día, con agua caliente y fijo.` : "",
  ].join(" "));
}

async function cargar() {
  clearTimeout(temporizador);
  const pedido = horas;
  try {
    const r = await fetch("api/historico?horas=" + pedido, { signal: AbortSignal.timeout(8000) });
    if (r.status === 401) return location.replace("entrar");
    if (!r.ok) throw new Error(r.status);
    const nuevos = await r.json();
    if (pedido !== horas) return;
    datos = nuevos;
    dibujar();
    tabla(datos.gasto);
    texto("desde-datos", datos.inicio ? "Escuchando desde " + fecha(datos.inicio) + ". En reposo, la temperatura llega cada 2 horas." : "");
  } catch {
    texto("desde-datos", "No llego al panel: el histórico puede ser antiguo.");
  }
  temporizador = setTimeout(cargar, 60000);
}

function apuntar(t) {
  cursor = Math.min(datos.hasta, Math.max(datos.desde, t));
  dibujar();
}
const tocar = (e) => {
  if (!datos) return;
  const caja = svg.getBoundingClientRect();
  apuntar(datos.desde + (e.clientX - caja.left - 30) / (caja.width - 34) * (datos.hasta - datos.desde));
};
svg.addEventListener("pointerdown", tocar);
svg.addEventListener("pointermove", tocar);
svg.addEventListener("keydown", (e) => {
  const sentido = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
  if (!sentido || !datos) return;
  e.preventDefault();
  apuntar((cursor ?? datos.hasta) + sentido * (datos.hasta - datos.desde) / 48);
});
for (const b of document.querySelectorAll("[data-horas]")) b.addEventListener("click", () => {
  horas = Number(b.dataset.horas);
  cursor = null;
  for (const o of document.querySelectorAll("[data-horas]")) o.setAttribute("aria-pressed", o === b);
  cargar();
});
new ResizeObserver(() => datos && dibujar()).observe(svg);
cargar();
})();
