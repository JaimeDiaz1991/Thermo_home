"use strict";
(() => {
const $ = (id) => document.getElementById(id);
const num = (v) => v.toLocaleString("es-ES", { maximumFractionDigits: 1 });
let temporizador, turno = 0;

function elemento(tipo, contenido) {
  const n = document.createElement(tipo);
  n.textContent = contenido;
  return n;
}

function pintar(d) {
  for (const b of document.querySelectorAll("[data-casa]")) b.setAttribute("aria-pressed", String(d.en_casa) === b.dataset.casa);
  const x = d.exterior;
  $("calle").textContent = x?.error
    ? "No consigo consultar el tiempo de tu calle ahora mismo."
    : x
    ? `En ${x.nombre}: ${num(x.ahora)} °C (mín. ${num(x.minima)}, máx. ${num(x.maxima)})`
    : "Aún no sé el tiempo de tu calle: falta decirme el municipio.";
  $("consejos").replaceChildren(...d.consejos.map((c) => {
    const li = document.createElement("li"), texto = document.createElement("div");
    texto.append(elemento("strong", c.titulo), elemento("p", c.texto));
    li.append(elemento("span", c.icono), texto);
    return li;
  }));
  const { pierde, gana } = d.ritmo;
  $("ritmo").textContent = [
    pierde ? `Sin calefacción pierde unos ${num(pierde)} °C por hora.` : "",
    gana ? `Calentando sube unos ${num(gana)} °C por hora.` : "",
    d.en_casa === null ? "Dime si estás en casa para afinar los consejos." : "",
  ].join(" ").trim() || "Todavía estoy midiendo cuánto tarda en enfriarse y calentarse.";
  const { completos, objetivo } = d.aprendizaje;
  $("progreso").max = objetivo;
  $("progreso").value = completos;
  $("progreso-texto").textContent = `${completos} de ${objetivo} días completos para comparar semanas.`;
  $("aprendido").replaceChildren(...d.dias.map((f) => {
    const fila = document.createElement("tr");
    const dia = new Date(f.dia + "T12:00").toLocaleDateString("es-ES", { weekday: "short", day: "numeric" });
    for (const t of [dia + (f.parcial ? " *" : ""), f.calle == null ? "–" : num(f.calle) + " °C",
      f.fuera_h == null ? "–" : num(f.fuera_h) + " h", f.horas == null ? "Sin datos" : num(f.horas) + " h"]) fila.insertCell().textContent = t;
    return fila;
  }));
}

async function cargar() {
  clearTimeout(temporizador);
  const mio = ++turno; // solo manda la última petición
  try {
    const r = await fetch("api/ahorro", { signal: AbortSignal.timeout(10000) });
    if (r.status === 401) return location.replace("entrar");
    if (!r.ok) throw new Error(r.status);
    const datos = await r.json();
    if (mio !== turno) return;
    pintar(datos);
  } catch {
    if (mio !== turno) return;
    $("calle").textContent = "No llego al panel: estos consejos pueden ser antiguos.";
  }
  temporizador = setTimeout(cargar, 60000);
}

for (const b of document.querySelectorAll("[data-casa]")) b.addEventListener("click", async () => {
  try {
    const r = await fetch("api/presencia", { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" },
      body: JSON.stringify({ en_casa: b.dataset.casa === "true" }), signal: AbortSignal.timeout(8000) });
    if (r.status === 401) return location.replace("entrar");
    if (!r.ok) throw new Error(r.status);
    cargar();
  } catch {
    $("calle").textContent = "No he podido guardar si estás en casa.";
  }
});
cargar();
})();
