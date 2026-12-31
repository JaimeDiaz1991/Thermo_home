"use strict";
const mensaje = document.getElementById("mensaje");

async function entrar(codigo) {
  mensaje.textContent = "Comprobando…";
  try {
    const r = await fetch("api/entrar", { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" },
      body: JSON.stringify({ codigo }), signal: AbortSignal.timeout(8000) });
    if (r.ok) return location.replace("./");
    mensaje.textContent = "Ese código no vale o ha caducado. Genera otro con «emparejar».";
  } catch {
    mensaje.textContent = "No llego al panel. ¿Sigue encendido?";
  }
}

document.getElementById("formulario").addEventListener("submit", (e) => {
  e.preventDefault();
  entrar(document.getElementById("codigo").value.trim());
});
// El código del QR va tras la almohadilla: el navegador no lo envía ni queda en registros.
const delQr = location.hash.slice(1);
if (delQr) {
  history.replaceState(null, "", location.pathname);
  entrar(delQr);
}
