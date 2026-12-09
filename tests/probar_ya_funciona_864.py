#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test: si el cliente contesta que YA FUNCIONA, el ticket se cierra (ticket #864), sin red.

QUÉ PASÓ. En el #864 la técnica dio el alta, le asignó los permisos y escribió «ya debería poder
acceder», preguntando de paso si el correo era el correcto. ITHOS lo dejó En espera —la pelota era
del cliente—. El cliente contestó «Es su correo, ya está funcionando» y ITHOS sólo vio QUE había
respondido: lo pasó a En curso y a las dos horas le dejó a la técnica la nota de «el cliente
respondió y todavía no le contestamos». Un ticket terminado, abierto y con el SLA corriendo.

LA REGLA. Si lo que contesta el cliente es que YA FUNCIONA, eso es la confirmación del cierre: se
cierra, y el técnico que lo trabajó se queda con el ticket (el reporte se lo cuenta a él).

LOS CUIDADOS:
  1. Filtro de texto barato antes de la IA; decide la IA y, si no contesta, no se toca nada.
  2. Si además PREGUNTA o PIDE otra cosa, no se cierra: hay algo que contestarle.
  3. Tiene que haber trabajado un TÉCNICO antes.
  4. Las notas internas de ITHOS no esconden lo que dijo el cliente (en el #864 la nota de
     «nadie le contestó» quedó DESPUÉS de su respuesta).

Uso:  python tests/probar_ya_funciona_864.py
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

import ciclo as CI                 # noqa: E402

FALLAS = []


def ok(cond, msg):
    print(("  OK   " if cond else "  FALLA ") + msg)
    if not cond:
        FALLAS.append(msg)


ITHOS, LAURA, BRIAN, PABLO = 28, 30, 7, 26
CFG = {"zona_horaria": "America/Argentina/Buenos_Aires",
       "horario_atencion": {"dias": [0, 1, 2, 3, 4, 5, 6], "desde": "00:00", "hasta": "23:59"},
       "tecnicos": [{"nombre": "Brian Sierra", "glpi_id": BRIAN},
                    {"nombre": "Laura Zaltron", "glpi_id": LAURA}],
       "integrador_glpi": {"ithos_user_id": ITHOS}}

TECNICA = {"id": 10, "users_id": LAURA, "is_private": 0, "date_creation": "2026-11-18 16:40:00",
           "content": "&#60;p&#62;Le asignamos los mismos permisos que Viviana Esposito. Ya debería "
                      "poder acceder con su usuario y contraseña temporal. ¿Nos confirma su correo? "
                      "Intuimos que es epalavecino@srt.gob.ar&#60;/p&#62;"}
NOTA_ESPERA = {"id": 11, "users_id": ITHOS, "is_private": 1, "date_creation": "2026-11-18 16:52:00",
               "content": "Nota interna (el cliente no la ve): el ticket queda a la espera de lo que "
                          "pidió el técnico."}
RECORDATORIO = {"id": 12, "users_id": ITHOS, "is_private": 0, "date_creation": "2026-11-19 09:00:00",
                "content": "Le recordamos que su ticket está a la espera de su confirmación."}
RESPUESTA = {"id": 13, "users_id": PABLO, "is_private": 0, "date_creation": "2026-11-19 09:59:00",
             "content": "&#60;p&#62;epalavecino@srt.gob.ar.&#60;/p&#62;&#60;p&#62;Es su correo, ya "
                        "esta funcionando&#60;/p&#62;"}
NOTA_SIN_ATENDER = {"id": 14, "users_id": ITHOS, "is_private": 1,
                    "date_creation": "2026-11-19 12:00:00",
                    "content": "Nota interna (el cliente no la ve): el cliente respondió y todavía "
                               "no le contestamos."}
CASO_864 = [TECNICA, NOTA_ESPERA, RECORDATORIO, RESPUESTA, NOTA_SIN_ATENDER]


class _Cli:
    def __init__(self, fu, status=2):
        self.fu, self.status = fu, status

    def tickets_recientes(self, n):
        return [{"id": 864, "status": self.status, "entities_id": 0,
                 "name": "Legajo 00162 - Palavecino Nilda Elisabet - Modulo Visitas a asignar"}]

    def abrir(self): pass
    def cerrar(self): pass

    def request(self, path, method=None, data=None):
        if path.startswith("/Ticket/864/ITILFollowup"):
            return self.fu
        if path.startswith("/User/"):
            return {"firstname": "Pablo", "realname": "Carballo"}
        return []


class _Tri:
    cfg_glpi = CFG

    def __init__(self, ia=True):
        self.ia, self.hecho = ia, []

    def cliente_confirma(self, texto): self.hecho.append(("ia", texto)); return self.ia
    def cliente_cancela(self, texto): return False
    def dejar_solo_al_que_resolvio(self, tid, autor): self.hecho.append(("solo", tid, autor)); return True
    def cerrar(self, tid): self.hecho.append(("cerrar", tid)); return True
    def poner_en_curso(self, tid): self.hecho.append(("en_curso", tid)); return True
    def avisar_tecnico_sin_atender(self, tid, desde, horas): self.hecho.append(("sin_atender", tid)); return True

    def __getattr__(self, _n):                 # el resto del ciclo no importa acá
        return lambda *a, **k: False


def correr(fu, ia=True, status=2, estado=None):
    tri = _Tri(ia)
    orig = CI.G.de_entidad
    CI.G.de_entidad = lambda tks, ent: tks
    try:
        anuncios = CI.gestionar_ciclo(_Cli(fu, status), tri, 0, {} if estado is None else estado)
    finally:
        CI.G.de_entidad = orig
    return tri.hecho, anuncios


print("\n=== 1 · El filtro barato: reconoce «ya funciona» y deja pasar lo demás sin gastar IA ===")
for txt in ["Es su correo, ya esta funcionando", "Listo, ya pudo ingresar. Gracias",
            "Perfecto, ya anda", "Quedó resuelto, muchas gracias", "Ya ficha bien"]:
    ok(bool(CI._RE_FUNCIONA.search(txt)) and not CI._RE_PIDE_MAS.search(txt),
       f"pasa al filtro: {txt}")
for txt in ["El legajo es 00162", "Adjunto la captura del error"]:
    ok(not CI._RE_FUNCIONA.search(txt), f"no gasta IA por: {txt}")
for txt in ["Ya funciona, pero ¿pueden darle también acceso a Pablo?",
            "Funciona el alta, aunque todavía no puede fichar",
            "Anda, además necesito otro usuario"]:
    ok(bool(CI._RE_PIDE_MAS.search(txt)), f"pide algo más, no se cierra: {txt}")

print("\n=== 2 · El caso real del #864: se cierra y se queda la técnica que lo resolvió ===")
hecho, anuncios = correr(CASO_864)
tipos = [h[0] for h in hecho]
ok(("ia", "epalavecino@srt.gob.ar. Es su correo, ya esta funcionando") in hecho,
   "la IA lee lo que contestó el cliente, en texto plano")
ok(("solo", 864, LAURA) in hecho, "la técnica que lo trabajó se queda con el ticket")
ok(("cerrar", 864) in hecho, "y el ticket se CIERRA")
ok(tipos.index("solo") < tipos.index("cerrar"), "primero se ordena la asignación y después se cierra")
ok("sin_atender" not in tipos and "en_curso" not in tipos,
   "no queda En curso ni se le reclama a la técnica")
ok(any("ya funciona" in a["texto"] for a in anuncios), "se avisa por los canales que se cerró")

print("\n=== 3 · Mismo caso en EN ESPERA (antes de que ITHOS lo pasara a En curso) ===")
hecho, _ = correr(CASO_864[:4], status=4)
ok(("cerrar", 864) in hecho and ("en_curso", 864) not in hecho,
   "se cierra directo, no pasa por En curso")

print("\n=== 4 · Ante la duda, NO se cierra ===")
hecho, _ = correr(CASO_864, ia=False)
ok("cerrar" not in [h[0] for h in hecho], "si la IA dice que no confirma, el ticket sigue")
est = {}
hecho, _ = correr(CASO_864, ia=None, estado=est)
ok("cerrar" not in [h[0] for h in hecho] and "funciona_vista" not in est.get("864", {}),
   "si la IA no contesta, no se toca y se reintenta en la próxima vuelta")
pide = dict(RESPUESTA, content="Ya funciona, pero ¿pueden darle acceso también a Pablo?")
hecho, _ = correr([TECNICA, pide])
ok(not any(h[0] in ("ia", "cerrar") for h in hecho),
   "si además pide otra cosa, ni se consulta la IA: hay algo que contestarle")
hecho, _ = correr([dict(RESPUESTA, id=5)])
ok(not any(h[0] in ("ia", "cerrar") for h in hecho),
   "sin un técnico que haya trabajado el ticket, no se cierra solo")

print("\n=== 5 · Una respuesta ya evaluada no se vuelve a mandar a la IA ===")
est = {}
correr(CASO_864, ia=False, estado=est)
hecho, _ = correr(CASO_864, ia=False, estado=est)
ok(not any(h[0] == "ia" for h in hecho), "la segunda vuelta no gasta otra llamada de IA")

print("\n=== 6 · Lo que escribe ITH va a la DERECHA, como ITHOS (#865) ===")
# GLPI guarda el lado al crear el comentario: a la derecha sólo si el autor está ASIGNADO. Brian
# comentó el #865 siendo observador (estaba asignado Lisandro) y quedó del lado del cliente.
movidos = []
BRIAN_IZQ = {"id": 20, "users_id": BRIAN, "is_private": 0, "timeline_position": 1,
             "date_creation": "2026-11-19 13:52:00", "content": "Le quitamos el PIN y le dimos acceso."}
CLIENTE_IZQ = dict(RESPUESTA, id=21, timeline_position=1)


class _TriDer(_Tri):
    def a_la_derecha(self, fid): movidos.append(fid); return fid != 99


tri = _TriDer(False)
est = {}
orig = CI.G.de_entidad
CI.G.de_entidad = lambda tks, ent: tks
try:
    CI.gestionar_ciclo(_Cli([BRIAN_IZQ, CLIENTE_IZQ]), tri, 0, est)
    ok(movidos == [20], "el comentario del técnico pasa a la derecha; el del cliente no se toca")
    movidos.clear()
    malo = dict(BRIAN_IZQ, id=99)
    CI.gestionar_ciclo(_Cli([malo]), tri, 0, est)
    CI.gestionar_ciclo(_Cli([malo]), tri, 0, est)
    ok(movidos == [99], "si GLPI no lo deja editar, no se reintenta en cada vuelta")
finally:
    CI.G.de_entidad = orig
TRI_SRC = open(os.path.join(APP, "central", "triage.py"), encoding="utf-8").read()
der = TRI_SRC[TRI_SRC.index("def a_la_derecha"):TRI_SRC.index("def a_confirmacion_del_cliente")]
ok('"_disablenotif": True' in der, "sin mandarle un correo al cliente por el retoque")

print("\n=== 7 · «Solución aprobada» es el botón Aprobar: cierra sin preguntarle a la IA (#799, #812) ===")
ok(bool(CI._RE_BOTON_APROBAR.match("Solución aprobada")) and bool(CI._RE_BOTON_APROBAR.match("Solucion aprobada.")),
   "se reconoce el texto que GLPI escribe al aprobar")
ok(not CI._RE_BOTON_APROBAR.match("Solución aprobada pero sigue sin fichar"),
   "sólo el texto exacto: si agrega algo, decide la IA")
ok(CI._solucion_resuelta([{"id": 1, "status": 3}]) == "aceptada"
   and CI._solucion_resuelta([{"id": 1, "status": 4}]) == "rechazada"
   and CI._solucion_resuelta([{"id": 1, "status": 2}]) is None,
   "estados de GLPI: 3 aprobada, 4 rechazada, 2 esperando (estaba corrido)")

print("\n=== 8 · Aprobó con el botón y GLPI lo cerró solo: igual se avisa en el grupo (#877) ===")
from datetime import timedelta                      # noqa: E402
from comun.horario import ahora_local               # noqa: E402
APROBO = {"id": 30, "users_id": PABLO, "is_private": 0, "content": "Solución aprobada",
          "date_creation": "2026-11-20 12:14:32"}
CIERRE_ITHOS = {"id": 31, "users_id": ITHOS, "is_private": 0,
                "content": "El cliente confirmó la solución. Cerramos el ticket."}


class _CliCerrado(_Cli):
    def __init__(self, fu, hace_min):
        super().__init__(fu, 6)
        self.cierre = (ahora_local(CFG) - timedelta(minutes=hace_min)).strftime("%Y-%m-%d %H:%M:%S")

    def tickets_recientes(self, n):
        return [{"id": 877, "status": 6, "entities_id": 0, "closedate": self.cierre,
                 "name": "Legajo 14616"}]

    def request(self, path, method=None, data=None):
        if path.startswith("/Ticket/877/ITILFollowup"):
            return self.fu
        return super().request(path, method, data)


def correr_cerrado(fu, hace_min, est):
    orig = CI.G.de_entidad
    CI.G.de_entidad = lambda tks, ent: tks
    try:
        return CI.gestionar_ciclo(_CliCerrado(fu, hace_min), _Tri(), 0, est)
    finally:
        CI.G.de_entidad = orig


est = {}
an = correr_cerrado([TECNICA, APROBO], 3, est)
ok(any("aprobó la solución" in a["texto"] and "877" in a["wa"] for a in an),
   "el cliente aprobó y GLPI lo cerró: se avisa en el grupo")
ok(not correr_cerrado([TECNICA, APROBO], 3, est), "una sola vez, no en cada vuelta")
ok(not correr_cerrado([TECNICA, APROBO], 90, {}),
   "un cierre viejo no se anuncia (tras un reinicio no repite aprobaciones de antes)")
ok(not correr_cerrado([TECNICA, APROBO, CIERRE_ITHOS], 3, {}),
   "si lo cerró ITHOS, ya avisó por su lado y no se repite")
ok(not correr_cerrado([TECNICA, dict(APROBO, content="Gracias")], 3, {}),
   "un cierre que no vino del botón Aprobar no se anuncia como aprobación")

print("\n=== 9 · Contestó, pero la pelota sigue de SU lado: queda En espera (#884) ===")
DIJO_884 = ("Buen día, informamos a la gente de meta sobre esta situación, estamos esperando la "
            "respuesta y solución")
RESP_884 = dict(RESPUESTA, id=40, content=DIJO_884, date_creation="2026-12-09 09:34:00")
SIN_ATENDER_884 = dict(NOTA_SIN_ATENDER, id=41, date_creation="2026-12-09 11:35:00")


class _TriGestiona(_Tri):
    def __init__(self, ia=True):
        super().__init__(False)                   # «ya funciona»: no
        self.gestiona = ia

    def cliente_gestiona(self, texto): self.hecho.append(("ia_gestiona", texto)); return self.gestiona
    def esperar_al_cliente(self, tid, dijo=""): self.hecho.append(("espera_cliente", tid)); return True


def correr_g(fu, ia=True, status=4, est=None):
    tri = _TriGestiona(ia)
    orig = CI.G.de_entidad
    CI.G.de_entidad = lambda tks, ent: tks
    try:
        an = CI.gestionar_ciclo(_Cli(fu, status), tri, 0, {} if est is None else est)
    finally:
        CI.G.de_entidad = orig
    return [h[0] for h in tri.hecho], an


ok(bool(CI._RE_GESTIONA.search(DIJO_884)), "el filtro reconoce el texto real del #884")
ok(not CI._RE_GESTIONA.search("El legajo es 00451"), "y no gasta IA en un dato suelto")
tipos, an = correr_g([TECNICA, NOTA_ESPERA, RECORDATORIO, RESP_884], status=4)
ok("ia_gestiona" in tipos and "espera_cliente" in tipos,
   "En espera + contesta que lo gestionan ellos: sigue En espera, con su nota interna")
ok("en_curso" not in tipos and "sin_atender" not in tipos,
   "no pasa a En curso ni se le reclama al técnico")
ok(any("gestionando de su lado" in a["wa"] for a in an), "se avisa en el grupo, citando lo que dijo")
tipos, _ = correr_g([TECNICA, NOTA_ESPERA, RECORDATORIO, RESP_884, SIN_ATENDER_884], status=2)
ok("espera_cliente" in tipos,
   "ya En curso y con la nota de «nadie le contestó» DESPUÉS (estado real del #884): vuelve a En espera")
MARCA = {"id": 42, "users_id": ITHOS, "is_private": 1,
         "content": "Nota interna (el cliente no la ve): el cliente lo está gestionando de su lado."}
tipos, _ = correr_g([TECNICA, NOTA_ESPERA, RECORDATORIO, RESP_884, MARCA], status=4)
ok("ia_gestiona" not in tipos and "en_curso" not in tipos,
   "con la nota ya puesta (p. ej. tras un reinicio): ni IA ni En curso, sigue esperando")
VUELVE = dict(RESPUESTA, id=43, content="Ya nos respondieron, les paso el dato: el legajo es 00451")
tipos, _ = correr_g([TECNICA, NOTA_ESPERA, RECORDATORIO, RESP_884, MARCA, VUELVE], ia=False, status=4)
ok("en_curso" in tipos, "cuando el cliente vuelve a escribir con lo que faltaba, se retoma (En curso)")
tipos, _ = correr_g([TECNICA, NOTA_ESPERA, RECORDATORIO, RESP_884], ia=False, status=4)
ok("espera_cliente" not in tipos and "en_curso" in tipos,
   "si la IA dice que no, sigue el camino de siempre (En curso)")
tipos, _ = correr_g([TECNICA, NOTA_ESPERA, RECORDATORIO, RESP_884], ia=None, status=4)
ok("espera_cliente" not in tipos and "en_curso" not in tipos,
   "si la IA no contesta, no se toca nada y se reintenta")

print()
if FALLAS:
    print(f"FALLARON {len(FALLAS)}")
    sys.exit(1)
print("TODO OK")
