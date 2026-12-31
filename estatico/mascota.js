"use strict";
// Dial, color de fondo y ánimo del radiador. Solo decora lo que ya sabe el panel.
const FRASES = {
  dormido: ["Me he quedado traspuesto: no tengo datos frescos", "Zzz… ahora mismo no sé cómo está la casa"],
  calentando: ["Pidiendo calor: esto se anima", "Me han pedido calor, allá voy", "Modo abrazo activado"],
  frio: ["Tarde de manta", "Brrr… pingüinos en el salón", "Los calcetines gordos no son opcionales"],
  fresco: ["Fresquito, con jersey se aguanta", "Ni frío ni calor: rebeca", "Buen momento para un caldo"],
  agusto: ["Aquí se está de lujo", "Temperatura de sofá", "Gustito del bueno"],
};

function animo(e) {
  if (e.conexion !== "conectado" || e.temperatura === null) return "dormido";
  if (e.demanda === "si") return "calentando";
  return e.temperatura < 17 ? "frio" : e.temperatura < 19.5 ? "fresco" : "agusto";
}

// Escala del dial: de 10 a 25 grados.
const fraccion = (v) => Math.min(1, Math.max(0, (v - 10) / 15));

function animar(e) {
  const portada = document.getElementById("portada"), actual = animo(e);
  const temp = e.temperatura;
  portada.dataset.animo = actual;
  if (document.body.dataset.animo !== actual) llenarCielo(actual);
  document.body.dataset.animo = actual;
  portada.style.setProperty("--tono", temp === null ? 215 : Math.round(215 + 170 * Math.min(1, Math.max(0, (temp - 15) / 7))) % 360);
  document.getElementById("arco").style.strokeDasharray = `${temp === null ? 0 : 75 * fraccion(temp)} 100`;
  const punto = document.getElementById("marca-consigna");
  const angulo = (135 + 270 * fraccion(e.consigna ?? 10)) * Math.PI / 180;
  punto.setAttribute("cx", e.consigna === null ? -20 : 100 + 84 * Math.cos(angulo));
  punto.setAttribute("cy", e.consigna === null ? -20 : 100 + 84 * Math.sin(angulo));
  // La frase cambia cada hora, no en cada refresco.
  const frase = FRASES[actual][new Date().getHours() % FRASES[actual].length];
  const caja = document.getElementById("frase");
  if (!FRASES[actual].includes(caja.textContent)) caja.textContent = frase;
}

// Partículas de fondo: nieve con frío, ascuas al pedir calor, estrellas dormido.
const CIELO = { frio: "❄", calentando: "●", dormido: "✦", fresco: "🍂", agusto: "✨" };

function llenarCielo(actual) {
  document.getElementById("cielo").replaceChildren(...Array.from({ length: 28 }, (_, i) => {
    const s = document.createElement("span");
    s.textContent = CIELO[actual];
    s.style.setProperty("--x", (i * 37) % 100 + "vw");
    s.style.setProperty("--dura", 6 + (i * 7) % 9 + "s");
    s.style.setProperty("--espera", -((i * 13) % 14) + "s");
    s.style.setProperty("--talla", 0.6 + ((i * 11) % 9) / 8 + "rem");
    return s;
  }));
}

// Tocar el radiador: salta y suelta otra frase.
let toques = 0;
document.getElementById("radiador").addEventListener("click", (ev) => {
  const boton = ev.currentTarget, lista = FRASES[document.body.dataset.animo];
  toques += 1;
  document.getElementById("frase").textContent = lista[(new Date().getHours() + toques) % lista.length];
  boton.classList.remove("salto");
  void boton.offsetWidth; // reinicia la animación
  boton.classList.add("salto");
});
