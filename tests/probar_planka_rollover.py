#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test del ROLLOVER de Planka (semanas por bloques del mes + cierre mensual + arrastre + miembros).

  NIVEL 1 (unitario, SIN red): bloques de semana dentro del mes, nombres, gaplessness, bordes.
  NIVEL 2 (integración, contra la Planka real): crea proyecto/semanas/MENSUAL, agrega al equipo como
          miembro, asigna, arrastra, y consolida el mes al cerrar (Julio->Agosto->Septiembre). TODO en
          proyectos 'ZZ_TEST_*' que se BORRAN en finally (jamás toca 'Julio'). Sin secretos hardcodeados:
          credenciales de env (PLANKA_URL/PLANKA_KEY/PLANKA_ITHOS/PLANKA_TEAM) o de central/clientes.json.

Uso:   python tests/probar_planka_rollover.py
"""
import os
import sys
import json
import tempfile
from datetime import date, datetime

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(RAIZ, "ITHOS")
sys.path.insert(0, APP)
sys.path.insert(0, os.path.join(APP, "central"))
os.environ["ITHOS_DATA"] = tempfile.mkdtemp(prefix="ithos_test_")

from comun import planka as PK          # noqa: E402
import planka_rollover as RO            # noqa: E402
import planka_integrador as PI          # noqa: E402

_fallos = []


def chk(cond, msg):
    print(("  [OK]   " if cond else "  [FALLA] ") + msg)
    if not cond:
        _fallos.append(msg)


class _FakeIA:
    """IA de mentira con la MISMA firma que el ProveedorIA real: chat(system, prompt, json_out, ...)."""
    def __init__(self, respuesta):
        self._r = respuesta

    def chat(self, system, prompt, json_out=True, max_tokens=None):
        return self._r


# =====================================================================  NIVEL 1: bloques (sin red)
def nivel1():
    print("\n=== NIVEL 1 · semanas por bloques del mes (sin red) ===")
    chk(RO.nombre_mes(2026, 8) == "Agosto 2026", "nombre_mes(2026,8) == 'Agosto 2026'")
    chk(RO.ultimo_dia(2026, 2) == 28 and RO.ultimo_dia(2026, 8) == 31, "ultimo_dia (feb=28, ago=31)")

    sem = RO.semanas_del_mes(2026, 8)
    chk(len(sem) == 5, f"Agosto tiene 5 bloques ({len(sem)})")
    chk(sem[0]["desde"] == date(2026, 8, 1) and sem[-1]["hasta"] == date(2026, 8, 31),
        "el 1er bloque arranca el 1 y el último termina el 31 (cierre limpio)")
    chk(all(s["desde"].month == 8 and s["hasta"].month == 8 for s in sem),
        "ningún bloque cruza a otro mes")
    chk(all((sem[i + 1]["desde"] - sem[i]["desde"]).days == 7 for i in range(len(sem) - 1)),
        "bloques separados 7 días")
    chk(sem[0]["nombre"] == "Semana 1 · 01–07/08", f"nombre del 1er bloque ({sem[0]['nombre']})")
    print("      Agosto 2026 -> " + ", ".join(s["nombre"] for s in sem))

    chk(len(RO.semanas_del_mes(2026, 2)) == 4, "Febrero (28d) = 4 bloques")
    chk(RO.semanas_del_mes(2026, 9)[-1]["hasta"] == date(2026, 9, 30), "Septiembre (30d) cierra el 30")

    chk(RO.semana_actual(date(2026, 8, 10))[2]["num"] == 2, "10/08 cae en la Semana 2")
    chk(RO.semana_actual(date(2026, 8, 31))[2]["num"] == 5, "31/08 cae en la Semana 5")
    chk(RO.semana_key(date(2026, 8, 10)) == "2026-08-W2", "semana_key(10/08) == '2026-08-W2'")
    chk(RO.semana_key(date(2026, 8, 8)) == RO.semana_key(date(2026, 8, 14)),
        "semana_key estable dentro del bloque")
    chk(RO.semana_key(date(2026, 8, 14)) != RO.semana_key(date(2026, 8, 15)),
        "semana_key cambia al bloque siguiente")
    chk(RO.mes_key(date(2026, 9, 1)) == "2026-09", "mes_key(01/09) == '2026-09' (sin cruce)")

    # GAPLESS: cada día de agosto cae en un bloque que lo contiene
    malos = 0
    for dd in range(1, 32):
        _y, _m, s = RO.semana_actual(date(2026, 8, dd))
        if not (s["desde"].day <= dd <= s["hasta"].day):
            malos += 1
    chk(malos == 0, f"gapless: cada día de agosto cae en su bloque ({malos} fuera)")


# =====================================================================  NIVEL 1b: seguimiento (sin red)
def nivel_seguimiento():
    print("\n=== NIVEL 1b · lógica del seguimiento (sin red) ===")
    cfg = {"url": "x", "api_key": "x",
           "usuarios": [{"planka_id": "U1", "nombre": "Ana Perez", "telefono": "1"}]}
    integ = PI.PlankaIntegrador(cfg, ia=None)
    u = cfg["usuarios"][0]

    def card(cid, lista, nombre):
        return (cid, {"nombre": nombre, "list": lista, "list_id": lista, "miembros": {"U1"}})

    snap = dict([card("c1", "haciendo", "Tarea A"), card("c2", "en_espera", "Tarea B"),
                 card("c3", "por_hacer", "Tarea C"), card("c4", "hecho", "Tarea D")])
    ahora = datetime(2026, 7, 27, 12, 0)
    txt = integ.seguimiento(u, snap, ahora)
    chk(bool(txt) and "Tarea A" in txt and "Tarea B" in txt, "seguimiento incluye Haciendo + En espera")
    chk(bool(txt) and "Tarea C" not in txt and "Tarea D" not in txt,
        "seguimiento NO incluye Por hacer ni Hecho")
    chk(integ._tiene_activas("U1", snap) is True, "_tiene_activas True cuando hay activas")

    snap2 = dict([card("c3", "por_hacer", "Tarea C"), card("c4", "hecho", "Tarea D")])
    chk(integ._tiene_activas("U1", snap2) is False, "_tiene_activas False cuando terminó las activas")
    q = integ.pregunta_siguiente(u, snap2)
    chk(bool(q) and "Terminaste" in q and "Tarea C" in q,
        "pregunta_siguiente felicita y ofrece lo de Por hacer")


# =====================================================================  NIVEL 1c: identidad (sin red)
def nivel_identidad():
    print("\n=== NIVEL 1c · identificación del remitente (sin red) ===")
    cfg = {"url": "x", "api_key": "x",
           "usuarios": [{"planka_id": "P1", "nombre": "Brian Sierra", "telefono": "5491156660181"}]}
    integ = PI.PlankaIntegrador(cfg, ia=None)
    chk(integ._usuario_de("5491156660181") is not None, "identifica por teléfono completo")
    chk(integ._usuario_de("1156660181") is not None, "identifica por últimos 10 dígitos")
    chk(integ._usuario_de("+54 9 11 5666-0181") is not None, "identifica con formato (+54, espacios, guiones)")
    chk(integ._usuario_de("", "Brian") is not None, "identifica por NOMBRE (PushName) cuando WhatsApp da LID")
    chk(integ._usuario_de("", "Brian Sierra") is not None, "identifica por nombre completo")
    chk(integ._usuario_de("5490000000000", "Nadie XYZ") is None, "no identifica a un desconocido")


# =====================================================================  NIVEL 2: integración (red)
def _conn():
    u, k, i = os.environ.get("PLANKA_URL"), os.environ.get("PLANKA_KEY"), os.environ.get("PLANKA_ITHOS")
    team = [x for x in (os.environ.get("PLANKA_TEAM") or "").split(",") if x.strip()]
    if u and k:
        return u, k, (i or ""), team
    try:
        d = json.load(open(os.path.join(APP, "central", "clientes.json"), encoding="utf-8"))
        for c in d.get("clientes", []):
            p = c.get("planka") or {}
            if p.get("url") and p.get("api_key"):
                team = [str(x.get("planka_id")) for x in p.get("usuarios", []) if x.get("planka_id")]
                return p["url"], p["api_key"], str(p.get("ithos_user_id") or ""), team
    except Exception:
        pass
    return None


def _borrar_tests(pk):
    try:
        items, inc = pk.proyectos()
    except Exception:
        return
    boards = inc.get("boards", []) if isinstance(inc, dict) else []
    for p in items:
        if str(p.get("name", "")).startswith("ZZ_TEST"):
            for b in boards:
                if str(b.get("projectId")) == str(p.get("id")):
                    try:
                        pk.borrar_board(b["id"])
                    except Exception:
                        pass
            try:
                pk._req(f"/api/projects/{p['id']}", "DELETE")
            except Exception:
                pass


def _cards_por_board(pk, board_id):
    inc = pk.board(board_id)
    id2clave = {str(l["id"]): RO.clave_lista(l.get("name")) for l in inc.get("lists", [])}
    out = {}
    for c in inc.get("cards", []):
        cl = id2clave.get(str(c.get("listId")))
        if cl:
            out.setdefault(cl, []).append(c.get("name"))
    return out


def nivel2():
    print("\n=== NIVEL 2 · integración contra Planka real (proyectos ZZ_TEST, se borran) ===")
    cn = _conn()
    if not cn:
        print("  [SKIP] sin credenciales (PLANKA_URL/PLANKA_KEY o clientes.json). Integración omitida.")
        return
    url, key, ithos, equipo = cn
    pk = PK.Planka(url, key)
    _borrar_tests(pk)
    try:
        _orig = RO.nombre_mes
        RO.nombre_mes = lambda a, m: f"ZZ_TEST {a}-{m:02d}"
        try:
            roll = RO.Rollover(pk, ithos, equipo)

            # --- asegurar_mes: proyecto + 5 semanas + MENSUAL + 4 listas cada uno
            info = roll.asegurar_mes(2026, 8)
            chk(len(info["semanas"]) == 5, f"asegurar_mes creó 5 boards de semana ({len(info['semanas'])})")
            chk(bool(info["mensual_board_id"]), "creó el board MENSUAL")
            btest = info["semanas"][2]
            chk(set(roll.asegurar_listas(btest)) == {"por_hacer", "haciendo", "en_espera", "hecho"},
                "cada semana tiene las 4 listas")
            info2 = roll.asegurar_mes(2026, 8)
            chk(info2["semanas"] == info["semanas"] and info2["mensual_board_id"] == info["mensual_board_id"],
                "asegurar_mes idempotente (no duplica boards)")

            # --- ARRASTRE al mes/semana nuevo: pasan Por hacer + Haciendo + En revisión/Esperando
            #     (todo lo NO terminado), cada una a su MISMA lista; 'Hecho' NO pasa (queda de archivo).
            bA, bB = info["semanas"][4], info["semanas"][5]
            lA = roll.asegurar_listas(bA)
            pk.crear_tarjeta(lA["por_hacer"], "AR Por hacer")
            pk.crear_tarjeta(lA["haciendo"], "AR Haciendo")
            pk.crear_tarjeta(lA["en_espera"], "AR En revisión")
            pk.crear_tarjeta(lA["hecho"], "AR Hecho")
            mov = roll.arrastrar(bA, bB)
            cA, cB = _cards_por_board(pk, bA), _cards_por_board(pk, bB)
            chk(mov == 3, f"arrastra 3 (Por hacer + Haciendo + En rev/Esperando), no 4 ({mov})")
            chk("AR Por hacer" in cB.get("por_hacer", []) and "AR Haciendo" in cB.get("haciendo", [])
                and "AR En revisión" in cB.get("en_espera", []),
                "las 3 NO terminadas pasan a su MISMA lista en el período nuevo")
            chk(cA.get("hecho") == ["AR Hecho"] and not cA.get("por_hacer")
                and not cA.get("haciendo") and not cA.get("en_espera"),
                "'Hecho' NO se arrastra (queda de archivo del mes)")

            # --- el EQUIPO quedó como miembro del board: se puede asignar (si no, daría 404)
            if equipo:
                lst = roll.asegurar_listas(btest)
                card = pk.crear_tarjeta(lst["por_hacer"], "Tarea para miembro")
                ok = pk.asignar(card["id"], equipo[0])
                inc = pk.board(btest)
                asignado = any(str(m.get("cardId")) == str(card["id"]) and str(m.get("userId")) == equipo[0]
                               for m in inc.get("cardMemberships", []))
                chk(ok and asignado, "se puede ASIGNAR a un miembro del equipo (quedó miembro del board)")
            else:
                print("  [SKIP] sin PLANKA_TEAM: no verifico asignación de equipo")

            # --- cierre de mes: copiar_a_mensual archiva TODO el mes en MENSUAL
            l2 = roll.asegurar_listas(btest)
            pk.crear_tarjeta(l2["haciendo"], "Archivo EN CURSO")
            pk.crear_tarjeta(l2["hecho"], "Archivo TERMINADA")
            copiadas = roll.copiar_a_mensual(2026, 8)
            mens = _cards_por_board(pk, info["mensual_board_id"])
            total_mens = sum(len(v) for v in mens.values())
            chk(copiadas >= 2 and total_mens == copiadas,
                f"copiar_a_mensual archivó {copiadas} tarjeta(s) en MENSUAL (hechas + pendientes)")
            chk("Archivo TERMINADA" in mens.get("hecho", []) and "Archivo EN CURSO" in mens.get("haciendo", []),
                "el archivo MENSUAL conserva la lista de cada tarjeta")

            # --- interpretar END-TO-END con IA simulada: identifica y MUEVE la tarjeta por NÚMERO
            if equipo:
                bt = info["semanas"][3]
                lt = roll.asegurar_listas(bt)
                card = pk.crear_tarjeta(lt["haciendo"], "Tarea interpretar demo")
                pk.asignar(card["id"], equipo[0])
                cfg_i = {"url": url, "api_key": key, "ithos_user_id": ithos, "board_id": bt,
                         "mes_legacy": "2099-12",   # queda en modo legacy: usa este board, sin rollover
                         "usuarios": [{"planka_id": equipo[0], "nombre": "Tester Uno", "telefono": "5491156660181"}]}
                it = PI.PlankaIntegrador(cfg_i, _FakeIA('{"accion":"mover","n":1,"lista":"hecho"}'))
                it._asegurar_listas()
                r = it.interpretar("5491156660181", "ithos, terminé la tarea demo", "Tester")
                chk(bool(r) and "hecho" in (r or "").lower(), f"interpretar responde que la movió ({r})")
                chk("Tarea interpretar demo" in _cards_por_board(pk, bt).get("hecho", []),
                    "la tarjeta quedó en Hecho tras 'terminé' (IA simulada, elección por número)")
                chk(it._usuario_de("", "Tester") is not None,
                    "interpretar identifica al remitente por nombre aunque no haya teléfono (LID)")
        finally:
            RO.nombre_mes = _orig

        # --- INTEGRADOR: Julio(legacy) -> Agosto (arrastra) -> Septiembre (cierra Agosto en MENSUAL)
        roll0 = RO.Rollover(pk, ithos, equipo)
        legacy_p = roll0.asegurar_proyecto("ZZ_TEST_LEGACY")
        legacy_b = roll0.asegurar_board(legacy_p, "MENSUAL", RO.POS)
        ll = roll0.asegurar_listas(legacy_b)
        pk.crear_tarjeta(ll["haciendo"], "Pendiente de Julio")
        cfg = {"url": url, "api_key": key, "ithos_user_id": ithos, "project_id": legacy_p,
               "board_id": legacy_b, "mes_legacy": "2026-07",
               "usuarios": [{"planka_id": e, "nombre": f"User {e[-3:]}", "telefono": ""} for e in equipo]}
        integ = PI.PlankaIntegrador(cfg, ia=None)
        RO.nombre_mes = lambda a, m: f"ZZ_TEST_M {a}-{m:02d}"
        try:
            integ._asegurar_periodo(datetime(2026, 7, 28, 10, 0))       # Julio: board legacy
            chk(integ.board_id == legacy_b, "en Julio usa el board mensual heredado")
            integ._asegurar_periodo(datetime(2026, 8, 10, 10, 0))       # Agosto: rota + arrastra
            ago_b = integ.board_id
            chk(ago_b not in (legacy_b, None), "en Agosto cambió al board semanal (bloque)")
            chk("Pendiente de Julio" in _cards_por_board(pk, ago_b).get("haciendo", []),
                "arrastró la tarea de Julio a Agosto (misma lista)")
            pk.crear_tarjeta(integ._clave_a_id["hecho"], "Terminada en Agosto")   # algo hecho en agosto
            sem1_ago = roll0.asegurar_mes(2026, 8)["semanas"][1]             # una semana que NO es la última
            if sem1_ago != ago_b:
                pk.crear_tarjeta(roll0.asegurar_listas(sem1_ago)["por_hacer"], "Trabada en semana 1")
            integ._asegurar_periodo(datetime(2026, 9, 5, 10, 0))        # Septiembre: cierra Agosto + arrastra
            sep_b = integ.board_id
            chk(sep_b not in (legacy_b, ago_b, None), "en Septiembre cambió a otro board (nuevo mes)")
            # Agosto quedó consolidado en su MENSUAL
            items_p, inc_p = pk.proyectos()
            ago_pid = next(str(p["id"]) for p in items_p if p["name"] == "ZZ_TEST_M 2026-08")
            ago_boards = {b["name"]: str(b["id"]) for b in inc_p.get("boards", []) if str(b.get("projectId")) == ago_pid}
            chk(list(ago_boards) == ["MENSUAL"],
                f"al cerrar Agosto quedó SÓLO su MENSUAL (como Julio): {sorted(ago_boards)}")
            arch = _cards_por_board(pk, ago_boards["MENSUAL"])
            chk("Terminada en Agosto" in arch.get("hecho", []) and "Pendiente de Julio" in arch.get("haciendo", []),
                "al cerrar Agosto, MENSUAL archivó TODO el mes (hecho + pendiente)")
            # lo pendiente se arrastró a Septiembre; lo hecho NO
            sep = _cards_por_board(pk, sep_b)
            chk("Pendiente de Julio" in sep.get("haciendo", []),
                "lo pendiente siguió a Septiembre (misma lista)")
            if sem1_ago != ago_b:
                chk("Trabada en semana 1" in sep.get("por_hacer", []),
                    "lo pendiente de una semana anterior (no la última) también pasó a Septiembre")
            chk("Terminada en Agosto" not in sum(sep.values(), []),
                "lo terminado NO se arrastró a Septiembre (quedó de historial)")
        finally:
            RO.nombre_mes = _orig

        # --- CIERRE DE AÑO (nombres TEMPORALES): junta los meses del año en "AÑO" y borra los mensuales
        _om, _oa = RO.nombre_mes, RO.nombre_anio
        RO.nombre_mes = lambda a, m: f"ZZ_TEST_Y {a}-{m:02d}"
        RO.nombre_anio = lambda a: f"ZZ_TEST_ANIO {a}"
        try:
            ry = RO.Rollover(pk, ithos, equipo)
            for mm in (11, 12):                                      # armo 2 meses del 2026 y los cierro
                inf = ry.asegurar_mes(2026, mm)
                l1 = ry.asegurar_listas(inf["semanas"][1])
                pk.crear_tarjeta(l1["por_hacer"], f"Tarea mes {mm}")
                ry.copiar_a_mensual(2026, mm)
            antes = [p["name"] for p in pk.proyectos()[0] if p["name"].startswith("ZZ_TEST_Y")]
            cop, borr = ry.consolidar_y_cerrar_anio(2026)
            items, inc = pk.proyectos()
            nombres = [p["name"] for p in items]
            chk(borr >= 2 and borr == len(antes), f"cierre de año: borró los {borr} proyectos mensuales")
            chk("ZZ_TEST_ANIO 2026" in nombres, "cierre de año: creó el proyecto 'AÑO 2026'")
            chk(not any(n.startswith("ZZ_TEST_Y ") for n in nombres),
                "cierre de año: no quedó ningún proyecto mensual suelto (todo en AÑO)")
            apid = next((p["id"] for p in items if p["name"] == "ZZ_TEST_ANIO 2026"), None)
            boards_anio = [b["name"] for b in inc.get("boards", []) if str(b.get("projectId")) == str(apid)]
            chk("Noviembre" in boards_anio and "Diciembre" in boards_anio,
                f"cierre de año: 'AÑO 2026' tiene un board por mes ({sorted(boards_anio)})")
            chk(cop >= 2, f"cierre de año: copió las tarjetas del año al archivo ({cop})")
        finally:
            RO.nombre_mes, RO.nombre_anio = _om, _oa
    finally:
        _borrar_tests(pk)
        try:
            items, _ = pk.proyectos()
            quedan = [p.get("name") for p in items if str(p.get("name", "")).startswith("ZZ_TEST")]
            chk(not quedan, f"limpieza: no quedaron proyectos de prueba ({quedan})")
            print("      proyectos actuales:", [p.get("name") for p in items])
        except Exception as e:
            print("  [WARN] no pude verificar limpieza:", e)


if __name__ == "__main__":
    nivel1()
    nivel_seguimiento()
    nivel_identidad()
    nivel2()
    print("\n" + ("=" * 60))
    if _fallos:
        print(f"RESULTADO: {len(_fallos)} FALLO(S):")
        for f in _fallos:
            print("   -", f)
        sys.exit(1)
    print("RESULTADO: TODO OK ✅")
