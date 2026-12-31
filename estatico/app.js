"use strict";
const $ = (id) => document.getElementById(id);
const CONEXION = {
  conectado: "Conectado",
  desconectado: "Termostato desconectado: se muestran los últimos valores",
  sin_escucha: "Sin escucha: los valores pueden ser antiguos",
  error: "No llego al panel: los valores pueden ser antiguos",
};
const DEMANDA = { si: "Sí", no: "No", desconocida: "Desconocido" };
const grados = (v) => v === null ? "–" : v.toLocaleString("es-ES", { minimumFractionDigits: 1 }) + " °C";
const hora = (v) => v ? new Date(v).toLocaleString("es-ES", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "Ninguno todavía";

function escribir(id, texto) {
  if ($(id).textContent !== texto) $(id).textContent = texto; // no repetir anuncios al lector de pantalla
}

function marcar(conexion) {
  escribir("conexion", CONEXION[conexion]);
  document.body.dataset.conexion = conexion;
}

async function actualizar() {
  try {
    const r = await fetch("api/estado", { signal: AbortSignal.timeout(8000) });
    if (r.status === 401) return location.replace("entrar");
    if (!r.ok) throw new Error(r.status);
    const e = await r.json();
    $("demo").hidden = !e.demo;
    $("enlace-accesos").hidden = !e.admin;
    animar(e);
    marcar(e.conexion);
    escribir("temperatura", grados(e.temperatura));
    escribir("consigna", grados(e.consigna));
    escribir("demanda", DEMANDA[e.demanda]);
    escribir("desde", e.demanda !== "desconocida" && e.demanda_desde ? "Desde " + hora(e.demanda_desde) : "");
    escribir("encendido", e.encendido == null ? "–" : e.encendido ? "Encendido" : "Apagado");
    escribir("modo", e.modo ?? "–");
    escribir("bateria", e.bateria == null ? "–" : e.bateria + " %");
    escribir("bloqueo", e.bloqueo == null ? "–" : e.bloqueo ? "Activado" : "Desactivado");
    escribir("dato", hora(e.dato));
    escribir("consultado", hora(e.consultado));
  } catch {
    marcar("error");
    animar({ conexion: "error", temperatura: null, consigna: null });
    escribir("demanda", DEMANDA.desconocida);
  }
  setTimeout(actualizar, 5000);
}
actualizar();
