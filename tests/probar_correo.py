#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test: correos al que abrió el ticket, con copia a soporte (19-nov-2026), sin red.

LA REGLA. Cuando se resuelve un ticket, y en cada recordatorio diario mientras el cliente no
confirma o no manda lo que le pedimos, ITHOS le escribe por CORREO al que ABRIÓ el ticket (el email
de su perfil), con copia a soporte@, lo mismo que deja en el ticket.

EL CUIDADO QUE IMPORTA. A un cliente que YA contestó no le puede llegar un «¿quedó solucionado?», ni
a un ticket cerrado ningún correo. Pasó en la prueba: se armó un correo para el #864 cuando el
cliente ya había respondido «ya está funcionando» y el ticket estaba cerrado. Por eso, antes de
escribirle a nadie, se vuelve a mirar el ticket mismo.

MODO PRUEBA. Con `solo_a` en la config todo va sólo a esa dirección, sin copia, y el asunto dice a
quién le habría llegado.

Uso:  python tests/probar_correo.py
"""

import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(RAIZ, "ITHOS")
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "central"))

from comun import correo as CO      # noqa: E402
import textos_ticket as TX          # noqa: E402
import triage as TRI                # noqa: E402

FALLAS = []


def ok(cond, msg):
    print(("  OK   " if cond else "  FALLA ") + msg)
    if not cond:
        FALLAS.append(msg)


print("\n=== 1 · Los tres correos: formales, breves y sin repetir ===")
from datetime import datetime          # noqa: E402
URL = "https://ayuda.intellihelp.tech/front/ticket.form.php?id=865"
a, t, h = TX.correo_ticket("resuelto", 865, "Legajo 07718", "Facundo", URL, None,
                           "Le quitamos el PIN y le volvimos a dar acceso.")
ok(a.startswith("Ticket #865 resuelto"), "resuelto: el asunto dice el número y que se resolvió")
ok(t.startswith("Hola, Facundo:") and "Le quitamos el PIN" in t and URL in t,
   "saluda por el nombre, cuenta la resolución y lleva el enlace")
ok(t.count("desde el ticket") == 1 and "no lo responda" not in t,
   "el pedido de confirmar en el ticket se dice UNA sola vez")
ok(">Responder ticket #865<" in h, "el botón dice «Responder ticket #N»")
ok("las respuestas a este correo no se procesan" in t, "el pie sólo aclara que es automático")
a, t, h = TX.correo_ticket("recordar_confirmacion", 651, "Molinete", "Facundo", URL,
                           datetime(2026, 9, 29, 10, 0), "x")
ok("Confirmación pendiente" in a and "fue resuelto el 29/09/2026" in t,
   "recordatorio: dice la FECHA en que se resolvió, no «hace N días hábiles»")
a, t, h = TX.correo_ticket("recordar_espera", 864, "Legajo", "", "", datetime(2026, 11, 18), "¿Correo?")
ok("Respuesta pendiente" in a and "desde el 18/11/2026" in t and t.startswith("Hola:"),
   "espera de un dato: con la fecha, y sin nombre no inventa uno")
a, t, h = TX.correo_ticket("resuelto", 1, "<b>x</b>", "Ana", URL, None, "<script>alert(1)</script>")
ok("<script>" not in h and "&lt;script&gt;" in h, "el HTML escapa lo que escribió el técnico")

print("\n=== 2 · Modo prueba y producción ===")
PRUEBA = {"remitente": "ithos@x", "clave_app": "k", "copia": "soporte@x", "solo_a": "brian@x"}
PROD = dict(PRUEBA, solo_a="")
para, cc, aviso = CO.destinos(PRUEBA, "cliente@srt")
ok(para == "brian@x" and cc == [] and "iría a cliente@srt" in aviso and "soporte@x" in aviso,
   "en prueba va sólo a Brian, sin copia, y el asunto dice a quién le habría llegado")
para, cc, aviso = CO.destinos(PROD, "cliente@srt")
ok(para == "cliente@srt" and cc == ["soporte@x"] and aviso == "",
   "en producción va al cliente con copia a soporte")
ok(CO.enviar({}, "a@b", "x", "y") is False, "sin configurar no se manda nada (y no rompe)")
VARIAS = dict(PROD, copia=["soporte@x", "RRHHCM@srt", "rrhhcm@srt", "cliente@srt"])
para, cc, _ = CO.destinos(VARIAS, "Cliente@SRT")
ok(cc == ["soporte@x", "RRHHCM@srt"],
   "copia a varios: sin repetir a nadie ni poner en copia al propio destinatario " + str(cc))
ok(CO.destinos(dict(PROD, copia="a@x, b@x"), "c@x")[1] == ["a@x", "b@x"],
   "también acepta las direcciones separadas por coma")

print("\n=== 3 · El resguardo: nunca a quien ya contestó ni a un ticket cerrado ===")
ITHOS, BRIAN, FACUNDO = 28, 7, 26
mandados = []
CO_enviar = CO.enviar
CO.enviar = lambda cfg, para, asunto, texto, html=None: mandados.append((para, asunto)) or True


class _Cli:
    def __init__(self, status, fu):
        self.status, self.fu = status, fu

    def abrir(self): pass
    def cerrar(self): pass

    def request(self, path, method=None, data=None):
        if path == "/Ticket/865":
            return {"id": 865, "status": self.status, "name": "Legajo 07718",
                    "users_id_recipient": FACUNDO, "solvedate": "2026-11-19 13:57:00"}
        if "ITILFollowup" in path:
            return self.fu
        if path == f"/User/{FACUNDO}":
            return {"firstname": "Facundo"}
        if path == f"/User/{FACUNDO}/UserEmail":
            return [{"email": "FMonaco@srt.gob.ar", "is_default": 1}]
        return []


TEC = {"id": 1, "users_id": BRIAN, "is_private": 0, "content": "Le quitamos el PIN.",
       "date_creation": "2026-11-19 13:52:00"}
PIDE = {"id": 2, "users_id": ITHOS, "is_private": 0, "content": "Su solicitud fue resuelta.",
        "date_creation": "2026-11-19 13:53:00"}
CONTESTA = {"id": 3, "users_id": FACUNDO, "is_private": 0, "content": "Ya funciona",
            "date_creation": "2026-11-19 14:10:00"}
CFG = {"glpi_url": "https://ayuda.intellihelp.tech/apirest.php", "correo": PROD,
       "tecnicos": [{"glpi_id": BRIAN}], "integrador_glpi": {"ithos_user_id": ITHOS}}


def tri_con(status, fu):
    tr = TRI.Triage.__new__(TRI.Triage)
    tr.cfg_glpi, tr.cli = CFG, _Cli(status, fu)
    return tr


try:
    mandados.clear()
    ok(tri_con(5, [TEC, PIDE])._correo(865, "resuelto") is True and
       mandados and mandados[0][0] == "FMonaco@srt.gob.ar",
       "resuelto y sin respuesta: le escribe al que ABRIÓ el ticket, al correo de su perfil")
    mandados.clear()
    ok(tri_con(5, [TEC, PIDE, CONTESTA])._correo(865, "recordar_confirmacion") is False
       and not mandados, "el cliente YA contestó: no sale ningún correo")
    mandados.clear()
    ok(tri_con(6, [TEC, PIDE])._correo(865, "recordar_confirmacion") is False and not mandados,
       "ticket CERRADO: no sale ningún correo")
    mandados.clear()
    ok(tri_con(2, [TEC])._correo(865, "resuelto") is False and not mandados,
       "ticket En curso (la pelota es nuestra): tampoco")
    sin = TRI.Triage.__new__(TRI.Triage)
    sin.cfg_glpi, sin.cli = dict(CFG, correo={}), _Cli(5, [TEC, PIDE])
    mandados.clear()
    ok(sin._correo(865, "resuelto") is False and not mandados, "sin el bloque `correo`, nada")

    # #877: en producción el triage usa el usuario de ITHOS, que NO puede leer /User (403). El
    # perfil del solicitante se lee con el token de LECTURA.
    class _CliItHos(_Cli):
        def request(self, path, method=None, data=None):
            if path.startswith("/User/"):
                raise RuntimeError("HTTP Error 403: Forbidden — ERROR_RIGHT_MISSING")
            return super().request(path, method, data)

    tr877 = tri_con(5, [TEC, PIDE])
    tr877.cli = _CliItHos(5, [TEC, PIDE])
    tr877._tok_lect = "token-de-lectura"
    usados = []
    G_sesion = TRI.G.sesion
    TRI.G.sesion = lambda cfg, tok=None: usados.append(tok) or _Cli(5, [TEC, PIDE])
    try:
        mandados.clear()
        ok(tr877._correo(865, "resuelto") is True and mandados
           and mandados[0][0] == "FMonaco@srt.gob.ar" and usados == ["token-de-lectura"],
           "con el usuario de ITHOS sin permiso sobre /User, el perfil se lee con el de lectura (#877)")
    finally:
        TRI.G.sesion = G_sesion

    print("\n=== 4 · El correo sale sólo si el comentario quedó en el ticket ===")
    tr = tri_con(5, [TEC, PIDE])
    llamados = []
    tr._correo = lambda tid, tipo: llamados.append(tipo) or True
    tr._followup = lambda tid, texto: True
    tr.pedir_confirmacion(865)
    tr.recordar_confirmacion(865)
    tr.recordar_espera(865, "datos")
    ok(llamados == ["resuelto", "recordar_confirmacion", "recordar_espera"],
       "pedido de confirmación, recordatorio y espera: cada uno con su correo")
    llamados.clear()
    tr._followup = lambda tid, texto: False
    tr.recordar_confirmacion(865)
    ok(llamados == [], "si GLPI rechazó el comentario, no se manda el correo")
finally:
    CO.enviar = CO_enviar

print()
if FALLAS:
    print(f"FALLARON {len(FALLAS)}")
    sys.exit(1)
print("TODO OK")
