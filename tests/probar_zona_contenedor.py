#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Test: el Gestor y el panel corren en hora de ARGENTINA, no en UTC (19-nov-2026), sin red.

QUÉ PASÓ. Los contenedores no tenían zona horaria y corrían en UTC. El registro del Gestor decía
17:59 cuando en la oficina eran las 14:59, y con eso se leyó mal la hora. Peor: GLPI guarda sus
fechas en hora argentina, y el código que las compara con "ahora" sin zona (la alerta de SLA en
riesgo, la antigüedad de los tickets del reporte, las fechas de SLA de respaldo) quedaba corrido
tres horas.

Uso:  python tests/probar_zona_contenedor.py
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


COMPOSE = open(os.path.join(RAIZ, "ITHOS", "docker-compose.yml"), encoding="utf-8").read()
for servicio in ("central", "panel"):
    m = re.search(rf"^  {servicio}:.*?(?=^  \w+:|\Z)", COMPOSE, re.S | re.M)
    bloque = m.group(0) if m else ""
    ok("TZ=America/Argentina/Buenos_Aires" in bloque,
       f"el contenedor «{servicio}» corre en hora de Argentina")

print()
if FALLAS:
    print(f"FALLARON {len(FALLAS)}")
    sys.exit(1)
print("TODO OK")
