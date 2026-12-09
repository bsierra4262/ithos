#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test: las pruebas que usan la mesa de ayuda REAL no tocan tickets que no crearon (09-dic-2026), sin red.

QUÉ PASÓ. `probar_ciclo.py` prueba el ciclo de vida completo contra GLPI de verdad: crea un ticket de
prueba, lo lleva hasta cerrado y lo borra. Pero le pasaba al ciclo la lista de TODOS los tickets
reales de SRT, con el código de la PC. Al correr la batería, el ciclo de la prueba le puso al #884
la nota de «lo está gestionando de su lado» y lo pasó a En espera, mientras producción, con otra
versión, lo devolvía a En curso.

LA REGLA. Toda prueba que corre `gestionar_ciclo` contra el GLPI real le pasa un cliente que sólo
devuelve los tickets que creó la propia prueba.

Uso:  python tests/probar_pruebas_aisladas.py
"""

import os
import re
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:  # noqa: BLE001
    pass

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FALLAS = []


def ok(cond, msg):
    print(("  OK   " if cond else "  FALLA ") + msg)
    if not cond:
        FALLAS.append(msg)


TESTS = os.path.join(RAIZ, "tests")
for nombre in sorted(os.listdir(TESTS)):
    if not nombre.endswith(".py") or nombre == os.path.basename(__file__):
        continue
    src = open(os.path.join(TESTS, nombre), encoding="utf-8").read()
    usa_glpi_real = re.search(r"G\.GLPIClient\(\s*gl\b", src) and "clientes.json" in src
    if not usa_glpi_real:
        continue
    for m in re.finditer(r"gestionar_ciclo\(\s*([^,]+),", src):
        arg = m.group(1).strip()
        ok(arg.startswith("_SoloEsteTicket("),
           f"{nombre}: el ciclo contra el GLPI real sólo ve los tickets de la prueba ({arg})")

src = open(os.path.join(TESTS, "probar_ciclo.py"), encoding="utf-8").read()
ok("def tickets_recientes" in src and "== int(tid" in src,
   "probar_ciclo.py: la lista de tickets se filtra por el ticket que creó la prueba")

src = open(os.path.join(TESTS, "probar_produccion.py"), encoding="utf-8").read()
ok("_SoloEsteTicket(cliente)" in src and "T.gestionar_ciclo = lambda" in src,
   "probar_produccion.py: el ciclo del vigilante sólo ve el ticket de la prueba")
ok("triage.procesar = lambda" in src and 'mio["tid"]' in src,
   "probar_produccion.py: el triage del vigilante no procesa tickets reales que entren durante la prueba")

print()
if FALLAS:
    print(f"FALLARON {len(FALLAS)}")
    sys.exit(1)
print("TODO OK")
