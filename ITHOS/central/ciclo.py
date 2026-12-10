#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
CICLO DE VIDA del ticket: qué hacer con uno que YA fue triado.

En cada vuelta lee los seguimientos y decide según lo que pasó:

  · el TÉCNICO resolvió por comentario   -> Resuelto + pedirle confirmación al cliente
  · el técnico pide COORDINAR algo       -> En espera + transmitirle el pedido al cliente
  · el CLIENTE respondió                 -> En curso, o En espera hasta el próximo día hábil si
                                            escribió fuera de horario (el SLA no corre de noche
                                            ni un fin de semana contra un equipo que no está)
  · el cliente NO responde               -> un recordatorio por día hábil y, a los 5, aviso al
                                            técnico asignado
  · le respondimos tarde                 -> aviso al técnico de que hace horas hábiles que el
                                            cliente espera

La verdad se lee SIEMPRE de la mesa de ayuda, no de la memoria: así sobrevive a un reinicio del
Gestor y nunca manda dos veces lo mismo.
"""

import os
import re
import sys
import logging
from datetime import datetime, timedelta

_AQUI = os.path.dirname(os.path.abspath(__file__))
for _p in (os.path.join(_AQUI, ".."), _AQUI):   # ITHOS/ y ITHOS/central/
    if _p not in sys.path:
        sys.path.insert(0, _p)
from comun import glpi as G         # noqa: E402
from comun.horario import (ahora_local as _ahora_local, en_horario_atencion,  # noqa: E402
                           dias_habiles_entre, horas_habiles_entre)
import cerebro                      # noqa: E402
from equipo import (TECNICOS, TECNICOS_HUMANOS, ids_humanos, ids_tecnicos,   # noqa: E402
                    _asignados_humanos, _nombres_por_id)
from textos_ticket import (_MARCA_CONFIRMACION, _MARCA_RECORDATORIO,       # noqa: E402
                           _MARCA_ESPERA_CLIENTE, _MARCA_PROCEDIMIENTO, _MARCA_PEDIDO_TECNICO,
                           _MARCA_RECORDATORIO_ESPERA, _MARCA_ESCALADA_ESPERA,
                           _MARCA_SIN_ATENDER, _DIAS_HABILES_ESCALADA, _HORAS_SIN_ATENDER,
                           _NOTA_PEDIR_PROCEDIMIENTO, _MARCA_EVIDENCIA, _MARCA_GESTIONA_CLIENTE)

log = logging.getLogger("ciclo")


def _nombre_usuario(cliente, uid, cfg=None):
    """Nombre de quien escribió, para nombrarlo en los avisos.

    Lee con el token de LECTURA (super admin / helpdesk), no con el de ITHOS: el perfil de ITHOS
    es acotado a propósito —crear y asignar tickets— y NO puede leer `/User`. Si se pidiera con su
    token, GLPI contesta 403 y todos los avisos dirían "usuario 27" en vez del nombre de la
    persona. Sin token de lectura configurado, se usa la sesión que venga."""
    try:
        cli = cliente
        tok = (cfg or {}).get("glpi_superadmin_token") or (cfg or {}).get("glpi_user_token")
        if tok:
            try:
                cli = G.sesion(cfg, tok)
            except Exception:  # noqa: BLE001
                cli = cliente
        u = cli.request(f"/User/{uid}")
        if isinstance(u, list):
            u = u[0] if u else {}
        n = f"{u.get('firstname') or ''} {u.get('realname') or ''}".strip()
        return n or u.get("name") or f"usuario {uid}"
    except Exception:  # noqa: BLE001
        return f"usuario {uid}"


def _es_aviso_confirmacion(f):
    """True si el followup `f` es un aviso de ITHOS pidiendo/recordando la confirmación."""
    if int(f.get("users_id") or 0) not in TECNICOS:
        return False
    c = str(f.get("content", "")).lower()
    return _MARCA_CONFIRMACION in c or _MARCA_RECORDATORIO in c


def _ya_pidio_confirmacion(fu):
    """True si ITHOS ya dejó el pedido (o un recordatorio) de confirmación en el ticket. Lee la
    verdad del propio GLPI (no el estado en memoria), así NO se repite el pedido tras un reinicio."""
    return any(_es_aviso_confirmacion(f) for f in fu)


# Palabras que pueden estar diciendo "den de baja esto". NO deciden nada: son el filtro barato que
# evita preguntarle a la IA por cada comentario de cada cliente en cada vuelta. Quien decide es
# `triage.cliente_cancela`, y ante la duda contesta que no.
_RE_CANCELA = re.compile(
    r"\b(cancel\w*|anul\w*|descart\w*|desestim\w*|duplicad\w*|sin\s+efecto|"
    r"d(?:ar|en|amos|oy)\s+de\s+baja|ya\s+no\s+(?:lo\s+)?(?:necesit|hace\s+falta)\w*|"
    r"no\s+va\s+m[aá]s|omitir|ignorar\s+este\s+ticket)\b", re.IGNORECASE)

# Lado del comentario en la línea de tiempo de GLPI (CommonITILObject::TIMELINE_RIGHT).
_DERECHA = 4

# Cuánto hacia atrás se mira un cierre hecho por el botón Aprobar para avisarlo en el grupo. Corto a
# propósito: el ciclo pasa cada minuto, y así un reinicio no vuelve a anunciar aprobaciones viejas.
_VENTANA_APROBADO = timedelta(minutes=30)

# Palabras que pueden estar diciendo «lo estamos gestionando de nuestro lado» (#884). Mismo papel que
# `_RE_FUNCIONA`: no deciden, sólo evitan gastar IA. Quien decide es `triage.cliente_gestiona`.
_RE_GESTIONA = re.compile(
    r"\b(esperando|aguardando|a\s+la\s+espera|consult\w*|informamos|informé|informe|derivad\w*|"
    r"derivamos|elevad\w*|elevamos|averigu\w*|revisando|verificando|gestionando|coordinando|"
    r"avisamos|les\s+aviso|les\s+avisamos|cuando\s+(?:tengamos|sepamos|nos\s+(?:respond|confirm)\w*)|"
    r"en\s+cuanto|apenas|proveedor\w*|tercero\w*|sector|[aá]rea|estamos\s+viendo|lo\s+vemos|"
    r"pendiente\w*|todav[ií]a\s+no\s+(?:tenemos|sabemos|nos))\b", re.IGNORECASE)


def _respuesta_del_cliente(fu, tecs, humanos):
    """Lo que escribió el CLIENTE después del último comentario de un técnico PERSONA o de un mensaje
    PÚBLICO de ITHOS. Las notas INTERNAS de ITHOS no cuentan como respuesta nuestra: el cliente no
    las ve, y no pueden esconder lo que dijo (en el #864 y el #884 la nota de «nadie le contestó»
    quedó después de su respuesta)."""
    base = max([int(f.get("id") or 0) for f in fu
                if int(f.get("users_id") or 0) in humanos
                or (int(f.get("users_id") or 0) in tecs and not int(f.get("is_private") or 0))]
               + [0])
    return [f for f in fu if int(f.get("id") or 0) > base
            and int(f.get("users_id") or 0) not in tecs]


def _espera_cliente_marcada(fu, desde_id):
    """True si ITHOS ya registró (nota interna) que el cliente lo está gestionando de su lado, DESPUÉS
    del mensaje `desde_id`. Se lee del propio GLPI: así un reinicio no lo vuelve a pasar a En curso."""
    return any(int(f.get("is_private") or 0) and int(f.get("id") or 0) > int(desde_id or 0)
               and _MARCA_GESTIONA_CLIENTE in str(f.get("content", "")).lower() for f in fu)


# Estado de una SOLUCIÓN en GLPI (CommonITILValidation): lo que hizo el cliente con ella.
_SOL_ESPERANDO, _SOL_APROBADA, _SOL_RECHAZADA = 2, 3, 4

# Lo que GLPI escribe SOLO en el ticket cuando el cliente aprieta Aprobar / Rechazar. No es algo que
# haya que interpretar: es el botón. Se reconoce sin preguntarle a la IA.
_RE_BOTON_APROBAR = re.compile(r"^\s*(soluci[oó]n\s+aprobada|solution\s+approved)\s*\.?\s*$", re.I)

# Palabras que pueden estar diciendo "ya funciona" (#864). Mismo papel que `_RE_CANCELA`: no deciden,
# sólo evitan gastar una llamada de IA por cada comentario. Quien decide es `triage.cliente_confirma`.
_RE_FUNCIONA = re.compile(
    r"\b(funcion\w*|anda\w*|resuel\w*|soluciona\w*|listo|perfecto|excelente|joya|genial|"
    r"correcto|todo\s+(?:ok|bien)|ya\s+(?:pud\w*|pued\w*|ingres\w*|entr\w*|acced\w*|fich\w*|"
    r"est[aá]\w*|qued\w*))\b", re.IGNORECASE)

# Si además de decir que funciona PREGUNTA o PIDE otra cosa, no se cierra: hay algo que contestarle.
_RE_PIDE_MAS = re.compile(
    r"\?|\b(pero|aunque|adem[aá]s|aparte|tambi[eé]n\s+(?:necesit|quer|pod|habr)\w*|"
    r"otra\s+(?:cosa|consulta|duda)|necesit\w*|sigue|todav[ií]a\s+no)\b", re.IGNORECASE)


def _es_pedido_al_cliente(f, tecs=None):
    """True si el followup `f` registra que el ticket quedó esperando una respuesta DEL CLIENTE.

    Son dos casos, y la diferencia es QUIÉN le pidió:

    (a) SE LO PIDIÓ ITHOS, en su primera respuesta, porque faltaba un dato. Ese mensaje es PÚBLICO
        y lleva `_MARCA_ESPERA_CLIENTE`. Una nota INTERNA no cuenta acá: si el cliente no la ve, no
        se le puede reclamar que conteste.

    (b) SE LO PIDIÓ EL TÉCNICO, con su propio comentario. Entonces ITHOS no le escribe nada al
        cliente —el pedido ya está y repetirlo quedaba poco profesional (#826)— y deja sólo una
        NOTA INTERNA con `_MARCA_PEDIDO_TECNICO`. Acá la nota SÍ cuenta: lo que el cliente tiene
        que contestar está a la vista igual, en el comentario del técnico; la nota es el registro
        interno de que la pelota es suya.

    `tecs`: ids del lado de soporte (por config del cliente); sin él, el equipo por defecto."""
    if int(f.get("users_id") or 0) not in (tecs or TECNICOS):
        return False
    texto = str(f.get("content", "")).lower()
    if int(f.get("is_private") or 0):
        return _MARCA_PEDIDO_TECNICO in texto
    return _MARCA_ESPERA_CLIENTE in texto or _MARCA_PEDIDO_TECNICO in texto


def _respondio_a(fu, es_pedido, tecs=None):
    """El comentario con el que el CLIENTE respondió al último pedido de ITHOS, o None.

    Se mide contra EL PEDIDO, no contra el último comentario de un técnico. Parece un detalle y no
    lo es: cuando un técnico contesta DESPUÉS del cliente —que es lo normal y lo que uno quiere—,
    la referencia se corría sola por delante de la respuesta y el ticket quedaba esperando para
    siempre algo que ya había llegado. Pasó de verdad: en el #651 el cliente contestó "sí, pueden
    correrlo", el técnico le respondió siete minutos después, y el ticket siguió EN ESPERA
    dieciséis días sin que nadie se enterara (en espera el SLA no corre, así que no chilla nada).

    `es_pedido`: qué cuenta como pedido de ITHOS (un dato que falta, o una confirmación)."""
    pedidos = [int(f.get("id") or 0) for f in fu if es_pedido(f)]
    if not pedidos:
        return None
    ultimo = max(pedidos)
    posteriores = sorted((f for f in fu
                          if int(f.get("id") or 0) > ultimo
                          and int(f.get("users_id") or 0) not in (tecs or TECNICOS)),
                         key=lambda f: int(f.get("id") or 0))
    return posteriores[-1] if posteriores else None


def _coordinacion_despues_de(fu, tec_fu_id, tecs=None):
    """True si ITHOS ya dejó un pedido al cliente POSTERIOR al comentario `tec_fu_id`. Así el
    pedido NO se repite para el MISMO comentario del técnico tras un reinicio (el estado en memoria
    se pierde), pero SÍ se puede volver a pedir si el técnico deja un comentario NUEVO más adelante.
    Lee la verdad del propio GLPI, no la memoria."""
    return any(_es_pedido_al_cliente(f, tecs) and int(f.get("id") or 0) > int(tec_fu_id or 0)
               for f in fu)


def _texto_plano(html):
    """Un comentario de GLPI en texto legible: para citarlo en un aviso y, sobre todo, para
    dárselo a la IA.

    GLPI guarda el contenido con las etiquetas ESCAPADAS ('&#60;p&#62;' por '<p>'), y el editor
    mete además un `style` gigante en cada párrafo. Si no se desescapa primero, sacar '<...>' no
    saca nada y lo que queda son miles de caracteres de CSS con el texto real perdido adentro.
    Por eso el desescapado va SIEMPRE antes de limpiar las etiquetas."""
    import html as _html
    t = _html.unescape(_html.unescape(str(html or "")))
    t = re.sub(r"<\s*br\s*/?>|</\s*p\s*>", " ", t, flags=re.I)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t)).strip()


def _ya_aviso_sin_atender(fu, desde_id):
    """True si YA se dejó el aviso de 'te contestaron y no respondiste' DESPUÉS del mensaje del
    cliente. Se lee del propio GLPI para no repetirlo tras un reinicio del Gestor."""
    return any(int(f.get("is_private") or 0) and int(f.get("id") or 0) > int(desde_id or 0)
               and _MARCA_SIN_ATENDER in str(f.get("content", "")).lower() for f in fu)


def _ultimo_id_cliente(fu, tecs=None):
    """Mayor id de followup de un NO técnico = la última vez que HABLÓ el cliente (0 si nunca)."""
    return max((int(f.get("id") or 0) for f in fu
                if int(f.get("users_id") or 0) not in (tecs or TECNICOS)), default=0)


def _espera_pendiente(fu, tecs=None):
    """(fecha del PRIMER pedido, fecha del ÚLTIMO aviso, motivo) si el ticket está esperando una
    respuesta DEL CLIENTE y todavía no contestó. None si no aplica. `motivo`:
      · 'datos'        -> le pedimos un DATO que falta (la primera respuesta del triage), o
      · 'confirmacion' -> tiene que CONFIRMAR/COORDINAR algo para que podamos avanzar.
    Pendiente = hay un pedido PÚBLICO de ITHOS POSTERIOR a lo último que dijo el cliente. Se lee del
    propio GLPI (no de la memoria) -> sobrevive reinicios y no manda recordatorios falsos: si el
    cliente ya respondió, el ciclo lo pasa a EN CURSO y esto deja de dar True."""
    avisos = [f for f in fu if _es_pedido_al_cliente(f, tecs)]
    if not avisos:
        return None
    if max(int(f.get("id") or 0) for f in avisos) <= _ultimo_id_cliente(fu, tecs):
        return None                          # el cliente ya contestó después del pedido
    fechas = sorted(d for d in (_parse_fecha(f.get("date_creation") or f.get("date"))
                                for f in avisos) if d)
    if not fechas:
        return None
    # El motivo lo define el ÚLTIMO pedido (es lo que estamos esperando AHORA): si ese pedido es la
    # PRIMERA respuesta del ticket (el primer followup público de ITHOS), falta un DATO; cualquier
    # pedido posterior es una COORDINACIÓN/confirmación planteada por el técnico.
    # `fechas[0]` (el PRIMER pedido) es la referencia para la escalada: mide cuánto lleva el ticket
    # trabado esperando al cliente, aunque en el medio le hayamos pedido otra cosa.
    publicos = [int(f.get("id") or 0) for f in fu
                if int(f.get("users_id") or 0) in (tecs or TECNICOS)
                and not int(f.get("is_private") or 0)]
    ultimo_pedido = max(int(f.get("id") or 0) for f in avisos)
    motivo = "datos" if publicos and ultimo_pedido == min(publicos) else "confirmacion"
    # Excepción: la 1ª respuesta puede estar pidiendo COORDINAR una visita en vez de un dato que
    # falta. Se reconoce por su frase estable, así el recordatorio le habla de confirmar el día y
    # no de "la información que le solicitamos", que no le pedimos.
    texto_ultimo = next((str(f.get("content", "")) for f in avisos
                         if int(f.get("id") or 0) == ultimo_pedido), "")
    if cerebro.MARCA_COORDINAR in texto_ultimo.lower():
        motivo = "confirmacion"
    if _MARCA_EVIDENCIA in texto_ultimo.lower():
        motivo = "datos"          # le pedimos la evidencia: el recordatorio habla de esa información
    return fechas[0], fechas[-1], motivo


# Tope ABSOLUTO de recordatorios que ITHOS puede dejarle a un cliente en UN MISMO ticket.
# El espaciado real es "uno por día hábil" y la escalada al técnico salta a los 5 días: un ticket
# sano nunca se acerca a este número. Es una red, no una regla de negocio — existe porque el
# espaciado depende de leer bien el ticket, y cuando esa lectura falló (la API de GLPI devolvía
# sólo los 50 seguimientos más viejos) el ciclo escribió 1.269 comentarios en seis horas y 10.525
# en otro. Pase lo que pase río arriba, de acá no pasa: se deja de insistir y se avisa al equipo.
_TOPE_RECORDATORIOS = 30


# Tickets cuyo tope ya se informó en esta corrida: el acumulado histórico no cambia, así que
# avisarlo en cada vuelta sólo sirve para tapar los errores de verdad.
_TOPE_INFORMADO = set()


def _recordatorios(fu, tecs=None):
    """Los recordatorios (de espera o de confirmación) que ya lleva el ticket."""
    return [f for f in fu
            if int(f.get("users_id") or 0) in (tecs or TECNICOS)
            and not int(f.get("is_private") or 0)
            and (_MARCA_RECORDATORIO_ESPERA in str(f.get("content", "")).lower()
                 or _MARCA_RECORDATORIO in str(f.get("content", "")).lower())]


def _cuantos_recordatorios(fu, tecs=None):
    """Cuántos recordatorios (de espera o de confirmación) lleva ya el ticket."""
    return len(_recordatorios(fu, tecs))


def _recordatorios_del_dia(fu, tecs=None, ahora=None):
    """Cuántos recordatorios salieron HOY. Es la medida del espaciado: por diseño sale UNO por día,
    así que dos o más en la misma fecha es exactamente el síntoma del bucle que escribió 19.555
    comentarios. El acumulado histórico, en cambio, no dice nada del estado actual."""
    hoy = (ahora or datetime.now()).date()
    fechas = (_parse_fecha(f.get("date_creation") or f.get("date"))
              for f in _recordatorios(fu, tecs))
    return sum(1 for d in fechas if d and d.date() == hoy)


def _puede_recordar(fu, tid, tecs=None, ahora=None):
    """False si el ticket YA superó el tope de recordatorios.

    El tope es la red de seguridad y no se toca. Lo que SÍ distingue esta función es por qué se
    llegó ahí, porque no es lo mismo:

      · varios recordatorios el MISMO día -> el espaciado está fallando AHORA: es un ERROR y hay
        que mirarlo, y se avisa cada vez que pase;
      · el tope alcanzado por acumulación histórica -> ya pasó, el ticket arrastra los
        recordatorios del bucle viejo y lo único correcto es dejar de escribirle al cliente, que
        es lo que se hace. Eso se informa UNA vez por corrida.

    Antes las dos situaciones salían como ERROR en cada vuelta. Con tres tickets arrastrando el
    acumulado viejo (#666, #673 y #680), eso eran ~1.180 líneas de ERROR por día por algo que ya
    estaba resuelto: la alarma no se podía apagar y tapaba los errores reales."""
    n = _cuantos_recordatorios(fu, tecs)
    if n < _TOPE_RECORDATORIOS:
        return True
    hoy = _recordatorios_del_dia(fu, tecs, ahora)
    if hoy > 1:
        log.error("Ciclo #%s: %d recordatorios HOY (y %d en total, tope %d). El espaciado diario "
                  "NO está funcionando: hay que mirarlo. No le escribo más al cliente.",
                  tid, hoy, n, _TOPE_RECORDATORIOS)
    elif tid not in _TOPE_INFORMADO:
        _TOPE_INFORMADO.add(tid)
        log.info("Ciclo #%s: %d recordatorios acumulados (tope %d), ninguno repetido hoy. Es el "
                 "arrastre del bucle viejo: no le escribo más al cliente a este ticket.",
                 tid, n, _TOPE_RECORDATORIOS)
    return False


def _ya_escalo_espera(fu):
    """True si ITHOS ya avisó al técnico (nota interna) que el cliente no responde. Lee GLPI, no la
    memoria -> no se repite la escalada tras un reinicio."""
    return any(int(f.get("users_id") or 0) in TECNICOS
               and _MARCA_ESCALADA_ESPERA in str(f.get("content", "")).lower() for f in fu)


def _esta_pospuesto(cfg, tid):
    """True si el ticket tiene una REACTIVACIÓN programada (lo pospusieron a un día/hora): entonces
    NO se le recuerda nada al cliente hasta esa fecha (el técnico decidió esperar)."""
    try:
        from comun import agenda
        cliente = cfg.get("nombre_cliente") or "cliente"
        return any(str(x.get("tid")) == str(tid) for x in agenda.pendientes(cliente))
    except Exception:  # noqa: BLE001
        return False


def _ya_pidio_procedimiento(fu):
    """True si ITHOS ya pidió (por nota interna) el procedimiento paso a paso (no repetir tras un
    reinicio). Lee la verdad de GLPI, no la memoria."""
    return any(int(f.get("users_id") or 0) in TECNICOS
               and _MARCA_PROCEDIMIENTO in str(f.get("content", "")).lower() for f in fu)


def _soluciones(cliente, tid, cache):
    """Las soluciones del ticket, leídas UNA sola vez por vuelta del ciclo.

    Antes se pedía `/Ticket/<id>/ITILSolution` dos veces seguidas para el MISMO ticket —una para
    saber si espera la confirmación y otra para ver qué botón apretó el cliente—, y una tercera
    al juntar el texto de la resolución. Multiplicado por cada ticket y por cada vuelta, es tráfico
    y latencia puro: la respuesta es la misma las tres veces."""
    tid = int(tid)
    if tid not in cache:
        try:
            sol = cliente.request(f"/Ticket/{tid}/ITILSolution")
        except Exception:  # noqa: BLE001
            sol = None
        cache[tid] = sol if isinstance(sol, list) else []
    return cache[tid]


def _solucion_resuelta(sol):
    """Qué hizo el cliente con la SOLUCIÓN desde la mesa de ayuda: 'aceptada', 'rechazada' o None.

    En GLPI el solicitante confirma o rechaza APRETANDO UN BOTÓN sobre la solución, no escribiendo.
    Mientras no la toca, la solución queda 'pendiente' (2) y esto devuelve None. Sin mirar esto, un
    cliente que rechaza y no escribe nada quedaba esperando para siempre: la solución figuraba
    rechazada y el ticket seguía en Resuelto sin que el equipo se enterara."""
    if not sol:
        return None
    ultima = sorted(sol, key=lambda s: int(s.get("id") or 0))[-1]
    # Estados de GLPI (CommonITILValidation): 1 sin aprobación, 2 ESPERANDO, 3 APROBADA,
    # 4 RECHAZADA. Estuvo corrido —el 3 se leía como «rechazada»— y cada vez que un cliente apretaba
    # APROBAR, ITHOS le pedía la evidencia de que seguía fallando y reabría el ticket que GLPI
    # acababa de cerrar (#799 y #812, 19-nov-2026).
    return {_SOL_APROBADA: "aceptada", _SOL_RECHAZADA: "rechazada"}.get(
        int(ultima.get("status") or 0))


def _espera_confirmacion(sol):
    """True si lo que el ticket espera del cliente es que CONFIRME que quedó resuelto.

    Se reconoce por tener una SOLUCIÓN cargada y todavía pendiente de su aprobación. Es lo que
    separa las dos esperas: si le pedimos un dato, cuando contesta el ticket vuelve a En curso;
    si le pedimos la confirmación, lo que contesta cierra el ticket o lo reabre."""
    if not sol:
        return False
    ultima = sorted(sol, key=lambda s: int(s.get("id") or 0))[-1]
    return int(ultima.get("status") or 0) == _SOL_ESPERANDO


def _texto_resolucion(sol, fu, humanos=None):
    """Junta el texto de la RESOLUCIÓN para que la IA juzgue si explica el procedimiento: la
    ITILSolution documentada (si hay) + el último comentario de un técnico HUMANO. '' si no hay nada."""
    partes = []
    for s in (sol or []):
        c = _texto_plano(s.get("content"))
        if c:
            partes.append(c)
    tec = [f for f in fu if int(f.get("users_id") or 0) in (humanos or TECNICOS_HUMANOS)]
    if tec:
        c = _texto_plano(tec[-1].get("content"))
        if c:
            partes.append(c)
    return "  ".join(partes).strip()


def _parse_fecha(s):
    """Parsea una fecha de GLPI ('YYYY-MM-DD HH:MM:SS') a datetime naive. None si no se puede."""
    txt = str(s or "")[:19]
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            return datetime.strptime(txt, fmt)
        except (ValueError, TypeError):
            pass
    return None


def _ultimo_aviso_confirmacion(fu):
    """Fecha del último aviso de confirmación de ITHOS (pedido o recordatorio), o None. Se usa
    para el recordatorio DIARIO de forma robusta ante reinicios (no depende del estado en memoria)."""
    fechas = [_parse_fecha(f.get("date_creation") or f.get("date"))
              for f in fu if _es_aviso_confirmacion(f)]
    fechas = [d for d in fechas if d]
    return max(fechas) if fechas else None


def _followups_por_ticket(cliente, tam=2000):
    """{ticket_id: [followups]} en UNA sola lectura masiva de ITILFollowup (paginada). Evita el
    N+1 del poller (una request por ticket). Devuelve None si la lectura masiva falla o no es una
    lista -> el llamador cae al modo por-ticket (mismo resultado, más lento pero correcto)."""
    mapa, inicio, vistos = {}, 0, 0
    while True:
        try:
            chunk = cliente.request(f"/ITILFollowup?range={inicio}-{inicio + tam - 1}")
        except Exception:  # noqa: BLE001
            return None
        if not isinstance(chunk, list):
            return None
        for f in chunk:
            if isinstance(f, dict):
                vistos += 1
                if str(f.get("itemtype")) == "Ticket":
                    mapa.setdefault(int(f.get("items_id") or 0), []).append(f)
        if len(chunk) < tam:                 # última página incompleta -> no hay más
            break
        inicio += len(chunk)                 # por lo DEVUELTO, no por lo pedido (GLPI puede acotar)
        if inicio > 1000000:                 # tope de seguridad
            break
    # Red de seguridad: si vimos followups pero NINGUNO mapeó a un Ticket (campos inesperados),
    # NO confiamos en el modo masivo -> None para caer al modo por-ticket (correcto y seguro).
    if vistos and not mapa:
        return None
    return mapa


def gestionar_ciclo(cliente, triage, entidad, estado):
    """Sync (se corre en thread). Gestiona el ciclo de vida de los tickets abiertos:
      - status 4 (EN ESPERA de info): el cliente responde -> EN CURSO; si no, recordatorio.
      - status 4 esperando que el cliente CONFIRME/COORDINE para avanzar: recordatorio DIARIO en
        días hábiles y, a los 5 días hábiles sin respuesta, aviso al TÉCNICO ASIGNADO.
      - status 5 (RESUELTO): ITHOS pide confirmación; si el cliente confirma -> CERRADO;
        si dice que sigue -> REABIERTO; si no responde -> recordatorio de confirmación.
    NUNCA cierra sin confirmación real del cliente. Devuelve anuncios {texto, wa, tel}: `tel` son
    los teléfonos del TÉCNICO ASIGNADO para @mencionarlo en WhatsApp (solo a él).
    Baseline = último followup de un técnico; un followup posterior de un NO técnico
    es una respuesta del cliente (robusto ante reinicios)."""
    anuncios = []
    cfg = getattr(triage, "cfg_glpi", None) or {}
    # QUIÉNES son "del lado de soporte" en ESTE cliente: sale de su config (`tecnicos`). Sin esto,
    # un técnico nuevo no se reconoce y todo lo que escribe se lee como si fuera el CLIENTE.
    tecs, humanos = ids_tecnicos(cfg), ids_humanos(cfg)
    try:
        tickets = G.de_entidad(cliente.tickets_recientes(40), entidad)
    except Exception:  # noqa: BLE001
        return anuncios

    _cache_asig = {}
    _cache_sol = {}        # soluciones por ticket: se leen UNA vez por vuelta (ver `_soluciones`)

    def asignado(tid):
        """(telefonos, nombres) del TÉCNICO ASIGNADO al ticket, para @mencionarlo SOLO a él. Se
        resuelve una vez por ticket y SOLO cuando hay algo que anunciar (nada de N+1 por ciclo)."""
        tid = int(tid)
        if tid not in _cache_asig:
            from comun import tickets as TK
            ids = _asignados_humanos(cliente, tid)
            _cache_asig[tid] = (TK.telefonos_asignados(cfg, ids),
                                TK.nombres_asignados(cfg, ids) or _nombres_por_id(ids))
        return _cache_asig[tid]

    def anunciar(tid, texto, wa):
        """Suma un anuncio del ticket con la @mención al asignado (y su nombre en el texto)."""
        tels, nombres = asignado(tid)
        if nombres:
            wa = f"{wa}\n👤 Asignado a: {', '.join(nombres)}"
        anuncios.append({"texto": texto, "wa": wa, "tel": tels})

    def _avisar_aprobado_en_glpi(t):
        """El cliente apretó APROBAR en la mesa de ayuda y GLPI cerró el ticket SOLO.

        Ese cierre no pasa por ITHOS: el ticket ya llega Cerrado y el ciclo no mira los cerrados,
        así que el grupo nunca se enteraba de que el cliente había confirmado (#877). Se avisa una
        vez, y sólo si el cierre es RECIENTE (`_VENTANA_APROBADO`): un reinicio del Gestor no vuelve
        a anunciar las aprobaciones viejas. Si el que cerró fue ITHOS (dejó su línea de cierre
        después de la aprobación), ya avisó por su lado y no se repite."""
        avisados = estado.setdefault("__aprobados__", [])
        if int(t["id"]) in avisados:
            return
        cierre = _parse_fecha(t.get("closedate"))
        if not cierre or not (timedelta(0) <= _ahora_local(cfg) - cierre <= _VENTANA_APROBADO):
            return
        try:
            fu = G.followups(cliente, t["id"])
        except Exception:  # noqa: BLE001
            return                              # se reintenta en la próxima vuelta
        del_cliente = [f for f in fu if int(f.get("users_id") or 0) not in tecs]
        if not del_cliente or not _RE_BOTON_APROBAR.match(
                _texto_plano(del_cliente[-1].get("content"))):
            return
        aprobo = del_cliente[-1]
        avisados.append(int(t["id"]))
        del avisados[:-500]                     # tope: no crece para siempre
        if any(int(f.get("id") or 0) > int(aprobo.get("id") or 0)
               and int(f.get("users_id") or 0) in tecs for f in fu):
            return                              # lo cerró ITHOS y ya lo anunció
        quien = _nombre_usuario(cliente, aprobo.get("users_id"), cfg)
        anunciar(t["id"],
                 f"El cliente {quien} aprobó la solución del ticket número {t['id']}. "
                 "Ticket cerrado.",
                 f"✅ *Ticket #{t['id']}* — {quien} aprobó la solución. Cerrado.")

    # Con MUCHOS tickets a revisar (abiertos + resueltos), traer TODOS los followups en UNA lectura
    # masiva evita el N+1 (una request por ticket). Con pocos (caso común) el modo por-ticket ya es
    # instantáneo. Si la lectura masiva falla, fu_map=None y se cae al modo por-ticket (mismo dato).
    relevantes = [t for t in tickets if int(t.get("status", 1)) in (1, 2, 4, 5)]
    fu_map = _followups_por_ticket(cliente) if len(relevantes) > 8 else None

    for t in tickets:
        tid = str(t.get("id"))
        status = int(t.get("status", 1))
        if status not in (1, 2, 4, 5):        # abiertos + resuelto (los cerrados no se tocan)
            estado.pop(tid, None)
            if status == 6:
                _avisar_aprobado_en_glpi(t)
            continue
        if fu_map is not None:
            fu = fu_map.get(int(t["id"]), [])
        else:
            try:
                # `followups()` PAGINA: sin `range` la API de GLPI devuelve sólo los 50 más VIEJOS
                # y el ciclo decidía sobre un ticket congelado en el pasado (ver comun/glpi.py).
                fu = G.followups(cliente, t["id"])
            except Exception:  # noqa: BLE001
                continue
        st = estado.setdefault(tid, {})
        base = max((int(f["id"]) for f in fu
                    if int(f.get("users_id") or 0) in tecs), default=0)
        nuevos = [f for f in fu if int(f["id"]) > base
                  and int(f.get("users_id") or 0) not in tecs]

        # LO QUE ESCRIBE ITH VA A LA DERECHA, como ITHOS. GLPI decide el lado al CREAR el comentario
        # y lo guarda: queda a la derecha sólo si el autor está ASIGNADO en ese momento. El equipo
        # está de OBSERVADOR en los tickets a propósito (si alguien de la mesa no está, otro toma el
        # caso), así que el que comenta un ticket que no tiene asignado quedaba a la IZQUIERDA, del
        # lado del cliente — y como se guarda, no se acomoda aunque después se lo asigne (#865).
        izq = [int(f["id"]) for f in fu if int(f.get("users_id") or 0) in tecs
               and int(f.get("timeline_position") or _DERECHA) != _DERECHA
               and int(f["id"]) not in st.setdefault("derecha_fallida", [])]
        if izq:
            st["derecha_fallida"] += [i for i in izq if not triage.a_la_derecha(i)]

        # ¿Un TÉCNICO HUMANO resolvió el ticket con un comentario? -> marcarlo Resuelto y pedirle
        # confirmación al cliente (mismo flujo que si lo pasaran a 'Resuelto' a mano). Solo en
        # tickets abiertos (no resueltos/cerrados) y una sola vez por comentario nuevo del técnico.
        if status in (1, 2, 4) and not _ya_pidio_confirmacion(fu):
            tec_fus = [f for f in fu if int(f.get("users_id") or 0) in humanos]
            ult = tec_fus[-1] if tec_fus else None
            if ult and int(ult["id"]) > int(st.get("ultimo_tec_fu", 0)):
                # GLPI guarda el comentario con las etiquetas ESCAPADAS ('&#60;p&#62;' por '<p>'),
                # así que sacar '<...>' a secas no saca NADA: a la IA le llegaban miles de
                # caracteres de CSS del editor y ni veía el texto. Pasó de verdad: un "quedó
                # solucionado" no se detectó porque el comentario eran 24.000 caracteres de estilos.
                cont = _texto_plano(ult.get("content"))
                # Interpretar el comentario del técnico necesita la IA. Si NO está disponible
                # (devuelve None), el comentario NO se da por visto: se reintenta en el próximo
                # ciclo. Antes se marcaba igual y el ticket quedaba trabado para siempre — pasó de
                # verdad: un técnico escribió "quedó solucionado" justo cuando la cadena de IA
                # estaba caída, y el ticket se quedó En curso aunque la IA volviera diez minutos
                # después.
                # INVARIANTE: `cont` es SIEMPRE el comentario de un TÉCNICO HUMANO (viene de
                # `tec_fus`), NUNCA del cliente. Si el CLIENTE escribe "coordinemos una reunión",
                # eso es una RESPUESTA suya y no dispara nada de esto.
                # ORDEN IMPORTANTE: primero se pregunta si queda algo EN MANOS DEL CLIENTE y recién
                # después si está resuelto. Un comentario puede decir "el acceso quedó solucionado"
                # y en la misma línea pedirle al cliente que escale algo para cerrarlo del todo:
                # eso NO es un cierre, es una ESPERA. Mientras la pelota sea del cliente el ticket
                # queda En espera; cuando responde vuelve a En curso, y así hasta que de verdad no
                # falte nada. Al revés se cerraba de más.
                pide = triage.tecnico_pide_confirmacion(cont)
                resolvio = None if pide else triage.tecnico_resolvio(cont)
                if pide is None or (not pide and resolvio is None):
                    continue                  # la IA no contestó: lo vemos en el próximo ciclo
                st["ultimo_tec_fu"] = int(ult["id"])
                if pide:
                    # El técnico le pidió algo al cliente -> EN ESPERA, y el SLA se pausa. ITHOS no
                    # le escribe nada: el pedido del técnico ya está en el ticket y es público;
                    # volver a decirlo con otras palabras quedaba poco profesional (#826).
                    # Sólo si NO estaba ya en espera y NO lo registramos ya por ESTE comentario.
                    if status != 4 and not _coordinacion_despues_de(fu, int(ult["id"]), tecs) \
                            and triage.poner_en_espera_pedido(t["id"]):
                        anunciar(
                            t["id"],
                            f"En el ticket número {t['id']} el técnico le pidió algo al cliente. "
                            "Lo dejé en espera para que el SLA no corra mientras responde.",
                            f"⏳ *Ticket #{t['id']}* — el técnico le pidió algo al cliente. En "
                            "ESPERA de su respuesta.")
                    continue                  # ya lo procesamos en este ciclo
                if resolvio:
                    # El técnico resolvió -> el ticket pasa a RESUELTO y se le pide al cliente que
                    # confirme. Se le pasa sólo QUIÉN resolvió, no el texto: ITHOS no carga ninguna
                    # solución, porque el comentario del técnico ES la resolución y ya está en el
                    # ticket, entero, con sus capturas y a su nombre. Cualquier cosa que ITHOS
                    # escribiera además —copia, resumen o el mismo texto crudo— terminaba diciendo
                    # lo mismo dos veces (#803, #831, #844).
                    # El que resolvió se queda con el ticket (SLA y @mención suyos). Si el cliente
                    # no contesta, se le recuerda una vez por día hábil.
                    if triage.a_confirmacion_del_cliente(t["id"],
                                                         autor=int(ult.get("users_id") or 0)):
                        st["confirm_pedido"] = True
                        anunciar(
                            t["id"],
                            f"El técnico resolvió el ticket número {t['id']}. Quedó en espera de "
                            "que el cliente confirme para cerrarlo.",
                            f"✅ *Ticket #{t['id']}* — resuelto por el técnico. En ESPERA de que "
                            "el cliente confirme para cerrarlo.")
                    continue                  # ya lo procesamos en este ciclo

        # ================= ¿EL CLIENTE YA DIJO SI QUEDÓ RESUELTO? =================
        # Se mira ANTES que el estado, y a propósito. Cuando el cliente responde, la mesa de ayuda
        # REABRE el ticket sola (pasa a En curso): si esto viviera dentro del "si está en espera",
        # su confirmación llegaría cuando el ticket ya no está en espera y se leería como un
        # comentario más. Pasó en producción: tres tickets con el cliente diciendo "listo, quedó
        # solucionado" y ninguno se cerró.
        # Lo que manda es que haya una SOLUCIÓN ESPERANDO SU APROBACIÓN. Mientras la haya, lo que
        # el cliente diga —o el botón que apriete— es la respuesta a eso.
        # "Esperando confirmación" es: hay una solución esperando su aprobación, o bien el ticket
        # figura RESUELTO y ya le pedimos que confirme (un técnico puede marcarlo resuelto a mano,
        # sin cargar solución). Fuera de Resuelto se exige la solución pendiente, que se apaga sola
        # al cerrar o reabrir: así un ticket ya reabierto no vuelve a procesar la misma respuesta.
        sol = _soluciones(cliente, t["id"], _cache_sol)   # UNA lectura, se reusa abajo
        espera_conf = (_espera_confirmacion(sol)
                       or (status == 5 and _ya_pidio_confirmacion(fu)))
        if status in (2, 4, 5) and espera_conf:
            veredicto = _solucion_resuelta(sol)                # ¿usó los botones?
            respuesta = _respondio_a(fu, _es_aviso_confirmacion, tecs)   # ¿o escribió?
            conf = {"aceptada": True, "rechazada": False}.get(veredicto)
            autor, dijo = "el cliente", ""
            if conf is None and respuesta:
                autor = _nombre_usuario(cliente, respuesta.get("users_id"), cfg)
                dijo = _texto_plano(respuesta.get("content"))
                conf = True if _RE_BOTON_APROBAR.match(dijo) else triage.cliente_confirma(dijo)
                if conf is None:
                    continue                   # la IA no está: se reintenta en el próximo ciclo
            if conf is True:
                if triage.cerrar(t["id"]):
                    anunciar(t["id"],
                             f"El cliente {autor} confirmó que el ticket número {t['id']} quedó "
                             "resuelto. Ticket cerrado.",
                             f"✅ *Ticket #{t['id']}* — {autor} confirmó. Cerrado.")
                estado.pop(tid, None)
                continue
            if conf is None:
                # Todavía no contestó. El ticket TIENE que estar EN ESPERA: es lo que dice la
                # verdad —la pelota es del cliente— y además ahí el SLA no corre. No se da por
                # hecho que el cambio de estado salió bien cuando se pidió la confirmación: se
                # comprueba en cada vuelta y se corrige. Pasó en el #651, que quedó En curso con
                # la solución ya esperando aprobación y la confirmación pedida.
                if status != 5:
                    # Quedó a medio camino: la solución está esperando aprobación pero el ticket
                    # figura en otro estado, y ahí la mesa de ayuda NO le dibuja al cliente los
                    # botones de aprobar/rechazar. Se corrige y se sigue en la próxima vuelta.
                    # Pasó en el #651: solución cargada, confirmación pedida y el ticket En curso.
                    if triage.marcar_resuelto(t["id"]):
                        log.info("Ciclo #%s: esperaba la confirmación pero figuraba en %s; vuelve "
                                 "a RESUELTO para que el cliente tenga los botones.",
                                 t["id"], status)
                    continue
                # Ya está como corresponde y el cliente todavía no contestó: sigue de largo, que
                # más abajo se le manda el recordatorio una vez por día hábil.
            if conf is False:
                # Dice que sigue fallando: antes de volver a revisar a ciegas algo que el técnico ya
                # dio por resuelto, ITHOS le pide la evidencia (foto/video del error, dónde, cuándo)
                # y el ticket queda EN ESPERA de eso (#849).
                if triage.pedir_evidencia(t["id"], t):
                    anunciar(t["id"],
                             f"El cliente {autor} indica que el ticket número {t['id']} sigue sin "
                             "resolverse. Le pedí la evidencia del error y quedó en espera.",
                             f"🔁 *Ticket #{t['id']}* — {autor} dice que sigue. Le pedí foto o "
                             "video del error, dónde y cuándo; queda en espera."
                             + (("\n_" + dijo[:300] + "_") if dijo else ""))
                estado.pop(tid, None)
                continue

        # ================= ¿EL CLIENTE DIO DE BAJA SU PEDIDO? =================
        # Lo que el cliente cancela no hay que resolverlo, ni esperarlo, ni recordárselo: se cierra.
        # Caso real (#827): escribió «Se cancela el ticket por corrección de Asunto» —lo había
        # cargado mal y lo iba a abrir de nuevo— y el ticket siguió En curso, con el SLA corriendo
        # contra un pedido que ya no existía.
        #
        # DÓNDE VA Y POR QUÉ. Después de la confirmación y sólo si NO hay una solución esperando su
        # aprobación: con una solución pendiente, lo que el cliente escribe es la respuesta A ESA
        # SOLUCIÓN (la aprueba o la rechaza) y eso tiene su propio camino, más arriba.
        #
        # EL FILTRO DE TEXTO VA ANTES QUE LA IA, y no es una optimización cosmética. Sin él habría
        # una llamada de IA por cada comentario de cada cliente en cada vuelta del ciclo —con la
        # cuota diaria que tenemos, eso se come el triage—. Y el filtro sólo puede equivocarse para
        # un lado: si no reconoce la palabra, no pasa nada y el ticket sigue como hasta ahora.
        # Nunca cierra de más. La IA es la que decide de verdad, y ante la duda contesta que no.
        if status in (1, 2, 4) and nuevos and not espera_conf:
            ult_cli = nuevos[-1]
            id_cli = int(ult_cli.get("id") or 0)
            dicho = _texto_plano(ult_cli.get("content"))
            if int(st.get("cancelacion_vista", 0)) != id_cli and _RE_CANCELA.search(dicho or ""):
                cancela = triage.cliente_cancela(dicho)
                if cancela is None:
                    continue              # la IA no está: no se decide nada por las dudas
                st["cancelacion_vista"] = id_cli
                if cancela:
                    quien = _nombre_usuario(cliente, ult_cli.get("users_id"), cfg)
                    if triage.cerrar_cancelado(t["id"]):
                        anunciar(t["id"],
                                 f"El cliente {quien} dio de baja el ticket número {t['id']}. "
                                 "Lo cerré.",
                                 f"🚫 *Ticket #{t['id']}* — {quien} lo dio de baja:\n"
                                 f"_{dicho[:300]}_\nCerrado.")
                    estado.pop(tid, None)
                    continue

        # ================= ¿EL CLIENTE YA DICE QUE FUNCIONA? =================
        # El técnico resuelve y en el MISMO comentario le pide algo al cliente («ya debería poder
        # acceder; ¿nos confirma su correo?»). El ciclo lo deja En espera —la pelota es del
        # cliente— y cuando el cliente contesta «es su correo, ya está funcionando», sólo veía QUE
        # respondió: lo pasaba a En curso y a las dos horas le reclamaba al técnico que nadie le
        # contestaba. Un ticket terminado, abierto y con el SLA corriendo (#864, y varios más).
        # Si lo que contesta es que YA FUNCIONA, eso es la confirmación del cierre: se cierra, y el
        # técnico que lo trabajó se queda con el ticket (el reporte se lo cuenta a él).
        #
        # Mismos cuidados que la baja: filtro de texto barato antes de la IA, la IA decide y ante
        # la duda no cierra. Y dos más, propios de este caso:
        #  · Tiene que haber trabajado un TÉCNICO antes: «ya funciona» sin que nadie haya hecho
        #    nada es otra cosa y lo mira una persona.
        #  · Si además PREGUNTA o PIDE OTRA COSA («funciona, pero ¿pueden también…?») no se cierra:
        #    hay algo que contestarle.
        # La respuesta se busca después del último comentario de un técnico PERSONA o de un mensaje
        # PÚBLICO de ITHOS: las notas internas de ITHOS (p. ej. el aviso de «nadie le contestó»)
        # no le contestan nada al cliente y no pueden esconder lo que dijo.
        if status in (1, 2, 4) and not espera_conf:
            ult_tec = max((int(f.get("id") or 0) for f in fu
                           if int(f.get("users_id") or 0) in humanos), default=0)
            base_resp = max([ult_tec] + [int(f.get("id") or 0) for f in fu
                                         if int(f.get("users_id") or 0) in tecs
                                         and not int(f.get("is_private") or 0)])
            resp = [f for f in fu if int(f.get("id") or 0) > base_resp
                    and int(f.get("users_id") or 0) not in tecs]
            if ult_tec and resp:
                id_cli = int(resp[-1].get("id") or 0)
                dicho = " ".join(_texto_plano(f.get("content")) for f in resp)
                if (int(st.get("funciona_vista", 0)) != id_cli and _RE_FUNCIONA.search(dicho)
                        and not _RE_PIDE_MAS.search(dicho)):
                    funciona = triage.cliente_confirma(dicho)
                    if funciona is None:
                        continue              # la IA no está: se reintenta en la próxima vuelta
                    st["funciona_vista"] = id_cli
                    if funciona:
                        quien = _nombre_usuario(cliente, resp[-1].get("users_id"), cfg)
                        resolvio = next(int(f.get("users_id") or 0) for f in reversed(fu)
                                        if int(f.get("id") or 0) == ult_tec)
                        triage.dejar_solo_al_que_resolvio(t["id"], resolvio)
                        if triage.cerrar(t["id"]):
                            anunciar(t["id"],
                                     f"El cliente {quien} confirmó que el ticket número {t['id']} "
                                     "ya funciona. Ticket cerrado.",
                                     f"✅ *Ticket #{t['id']}* — {quien} confirmó que ya funciona:\n"
                                     f"_{dicho[:300]}_\nCerrado.")
                        estado.pop(tid, None)
                        continue

        # ============ ¿LO QUE CONTESTÓ DEJA LA PELOTA DE SU LADO? ============
        # «Informamos a la gente de Meta, estamos esperando la respuesta y solución» (#884): el
        # cliente contestó, pero el que tiene que mover es él (o un tercero de su lado). Antes el
        # ciclo sólo veía QUE respondió: lo pasaba a En curso y a las dos horas le reclamaba al
        # técnico que nadie le contestaba. Ahora queda EN ESPERA, con una nota interna que lo
        # registra, y se retoma solo cuando el cliente vuelve a escribir.
        # Mismos cuidados que «ya funciona»: filtro de texto barato antes de la IA, decide la IA,
        # ante la duda no se toca (lo mira un técnico), y una respuesta ya evaluada no se vuelve a
        # mandar a la IA. Va DESPUÉS de «ya funciona»: si dice que funciona, se cierra.
        if status in (1, 2, 4) and not espera_conf:
            resp = _respuesta_del_cliente(fu, tecs, humanos)
            if resp:
                id_cli = int(resp[-1].get("id") or 0)
                dicho = " ".join(_texto_plano(f.get("content")) for f in resp)
                if (not _espera_cliente_marcada(fu, id_cli)
                        and int(st.get("gestiona_vista", 0)) != id_cli
                        and _RE_GESTIONA.search(dicho)):
                    gestiona = triage.cliente_gestiona(dicho)
                    if gestiona is None:
                        continue                  # la IA no está: se reintenta en la próxima vuelta
                    st["gestiona_vista"] = id_cli
                    if gestiona:
                        quien = _nombre_usuario(cliente, resp[-1].get("users_id"), cfg)
                        if triage.esperar_al_cliente(t["id"], dicho):
                            anunciar(t["id"],
                                     f"El cliente {quien} respondió el ticket número {t['id']}: lo "
                                     "está gestionando de su lado. Queda en espera.",
                                     f"⏳ *Ticket #{t['id']}* — {quien} respondió que lo están "
                                     f"gestionando de su lado:\n_{dicho[:300]}_\nQueda EN ESPERA.")
                        estado.pop(tid, None)
                        continue

        if status == 4:                       # EN ESPERA de un DATO o de coordinar algo
            # (la espera de la CONFIRMACIÓN se resolvió más arriba, sin mirar el estado)
            respuesta = _respondio_a(fu, lambda f: _es_pedido_al_cliente(f, tecs), tecs)
            if respuesta and _espera_cliente_marcada(fu, int(respuesta.get("id") or 0)):
                pass                           # respondió que lo gestiona de su lado (#884): sigue
            elif respuesta:                    # el cliente respondió
                autor = _nombre_usuario(cliente, respuesta.get("users_id"), cfg)
                dijo = _texto_plano(respuesta.get("content"))
                # FUERA DE HORARIO: no se pasa a EN CURSO. Si se pasara, el SLA correría toda la
                # noche o todo el fin de semana contra un equipo que no está trabajando y el lunes
                # el ticket nacería vencido. Queda EN ESPERA y se reabre solo al abrir la jornada.
                if not en_horario_atencion(cfg):
                    dt = triage.esperar_hasta_horario(t["id"], dijo)
                    cuando = dt.strftime("%A %d/%m a las %H:%M") if dt else "el próximo día hábil"
                    anunciar(t["id"],
                             f"El cliente {autor} respondió el ticket número {t['id']} fuera del "
                             f"horario de atención. Lo dejé en espera y se retoma {cuando}.",
                             f"🔔 *Ticket #{t['id']}* — {autor} respondió (fuera de horario):\n"
                             f"_{dijo[:300]}_\n⏸️ Queda en espera para que el SLA no corra; se "
                             f"retoma solo *{cuando}*.")
                elif triage.poner_en_curso(t["id"]):
                    anunciar(t["id"],
                             f"El cliente {autor} respondió el ticket número "
                             f"{t['id']}. Vuelve a estar en curso.",
                             f"🔔 *Ticket #{t['id']}* — {autor} respondió. En curso otra vez.\n"
                             f"_{dijo[:300]}_")
                estado.pop(tid, None)
            else:
                # NO se envían recordatorios automáticos genéricos ("esperamos su respuesta"): eran
                # ruido y muchas veces FALSOS (el ticket puede estar pospuesto o en gestión por
                # soporte). ÚNICA excepción, porque acá SÍ le pedimos algo CONCRETO: el ticket está
                # esperando que el CLIENTE responda —un DATO que le pedimos o una CONFIRMACIÓN para
                # poder avanzar— y el SLA queda pausado en 'En espera'. Entonces sí:
                #   · un recordatorio POR DÍA HÁBIL, a la misma hora (la de apertura), hasta que
                #     responda (cuando responde, el 'if nuevos' de arriba lo pasa a EN CURSO), y
                #   · a los 5 días hábiles sin respuesta, aviso al TÉCNICO ASIGNADO (nota interna
                #     privada + WhatsApp @mencionándolo) para que decida.
                # Si el ticket está POSPUESTO (reactivación agendada), no se molesta a nadie.
                espera = _espera_pendiente(fu, tecs)
                if espera and not _esta_pospuesto(cfg, t["id"]):
                    primero, ultimo, motivo = espera
                    ahora = _ahora_local(cfg)
                    # El recordatorio sale DENTRO del horario de atención del cliente (default
                    # Lun-Vie 09:00-18:00, su zona): nunca de noche ni un fin de semana. Uno por día.
                    if (en_horario_atencion(cfg) and ultimo.date() < ahora.date()
                            and _puede_recordar(fu, t["id"], tecs)):
                        if triage.recordar_espera(t["id"], motivo):
                            log.info("Ciclo #%s: recordatorio diario al cliente (%s; en espera "
                                     "desde %s).", t["id"], motivo, primero.date())
                    habiles = dias_habiles_entre(cfg, primero, ahora)
                    if (habiles >= _DIAS_HABILES_ESCALADA and not st.get("escalado_espera")
                            and not _ya_escalo_espera(fu)):
                        st["escalado_espera"] = True
                        triage.avisar_tecnico_sin_respuesta(t["id"], habiles, motivo)
                        que = ("la información que le pedimos" if motivo == "datos"
                               else "el pedido de coordinación")
                        anunciar(t["id"],
                                 f"El ticket número {t['id']} lleva {habiles} días hábiles en "
                                 f"espera y el cliente no respondió.",
                                 f"⌛ *Ticket #{t['id']}* — {habiles} días hábiles sin respuesta del "
                                 f"cliente a {que}. Requiere una definición: contactarlo, "
                                 "posponerlo o cerrarlo.")

        elif status in (1, 2) and nuevos:     # NUEVO / EN CURSO y el cliente escribió algo
            # La pelota está de NUESTRO lado. Dos cosas que antes no pasaban y dolían:
            #  1) Si escribió FUERA del horario, el ticket quedaba EN CURSO y el SLA corría toda la
            #     noche o el fin de semana entero contra un equipo que no está: el lunes ya nacía
            #     vencido. Ahora queda EN ESPERA y se reabre solo al abrir la jornada.
            #  2) Nadie se enteraba de que el cliente había escrito. Ahora se avisa por los canales
            #     con lo que dijo, y si pasan horas HÁBILES sin que le contestemos, el técnico
            #     asignado recibe el aviso —una vez por día hábil— hasta que lo atienda.
            autor = _nombre_usuario(cliente, nuevos[-1].get("users_id"), cfg)
            dijo = _texto_plano(nuevos[-1].get("content"))
            ultimo_id = int(nuevos[-1].get("id") or 0)
            if not en_horario_atencion(cfg):
                if int(st.get("espera_horario", 0)) != ultimo_id:
                    st["espera_horario"] = ultimo_id
                    dt = triage.esperar_hasta_horario(t["id"], dijo)
                    cuando = dt.strftime("%d/%m a las %H:%M") if dt else "el próximo día hábil"
                    anunciar(t["id"],
                             f"El cliente {autor} respondió el ticket número {t['id']} fuera del "
                             f"horario de atención. Lo dejé en espera y se retoma {cuando}.",
                             f"🔔 *Ticket #{t['id']}* — {autor} escribió (fuera de horario):\n"
                             f"_{dijo[:300]}_\n⏸️ En espera para que el SLA no corra; se retoma "
                             f"solo *{cuando}*.")
            else:
                if int(st.get("avisada_respuesta", 0)) != ultimo_id:
                    st["avisada_respuesta"] = ultimo_id
                    anunciar(t["id"],
                             f"El cliente {autor} escribió en el ticket número {t['id']}.",
                             f"🔔 *Ticket #{t['id']}* — {autor} escribió:\n_{dijo[:300]}_\n"
                             "El ticket está EN CURSO, esperando nuestra respuesta.")
                desde = _parse_fecha(nuevos[-1].get("date_creation") or nuevos[-1].get("date"))
                horas = horas_habiles_entre(cfg, desde, _ahora_local(cfg)) if desde else 0
                hoy = _ahora_local(cfg).date()
                if horas >= _HORAS_SIN_ATENDER and st.get("aviso_sin_atender") != hoy \
                        and not _ya_aviso_sin_atender(fu, ultimo_id):
                    st["aviso_sin_atender"] = hoy
                    triage.avisar_tecnico_sin_atender(t["id"], desde, horas)
                    anunciar(t["id"],
                             f"En el ticket número {t['id']} el cliente respondió hace "
                             f"{int(horas)} horas hábiles y todavía no le contestamos.",
                             f"⚠️ *Ticket #{t['id']}* — {autor} respondió hace *{int(horas)} h "
                             "hábiles* y sigue sin respuesta nuestra. La pelota es nuestra: "
                             "contestale o dejá asentado qué se está haciendo.")

        elif status == 5:                     # RESUELTO = esperando que el cliente confirme
            # (aprobar/rechazar y la respuesta escrita se resuelven arriba, sin mirar el estado)
            # Feedback INTERNO al equipo (para la BASE DE CONOCIMIENTO): si la resolución NO explica el
            # PROCEDIMIENTO (no hay solución, o es un 'listo/solucionado' vago sin explicar cómo), ITHOS
            # le pide al técnico por nota PRIVADA que documente PASO A PASO qué hizo. Se revisa una vez
            # por sesión (st) y una sola vez por ticket (marcador en GLPI). El cliente NO lo ve.
            if not st.get("rev_solucion"):
                st["rev_solucion"] = True
                if not _ya_pidio_procedimiento(fu):
                    resol = _texto_resolucion(sol, fu, humanos)
                    explica = triage.explica_procedimiento(resol) if resol else False
                    if explica is False:      # False EXPLÍCITO (no None -> IA caída): no explica -> pedir
                        triage.nota_interna(t["id"], _NOTA_PEDIR_PROCEDIMIENTO)
            if not st.get("confirm_pedido") and _ya_pidio_confirmacion(fu):
                st["confirm_pedido"] = True    # ya se pidió antes (p. ej. reinicio) -> no repetir
            if not st.get("confirm_pedido"):
                if triage.pedir_confirmacion(t["id"]):
                    st["confirm_pedido"] = True
            else:
                # RESUELTO, confirmación ya pedida y SIN respuesta del cliente todavía: recordatorio
                # UNA VEZ POR DÍA HÁBIL, a la misma hora y DENTRO del horario de atención (no de
                # noche ni un fin de semana), para que confirme o avise que sigue. La respuesta del
                # cliente (elif de arriba) SIEMPRE tiene prioridad y corta los recordatorios; al
                # cerrar (status 6) el ticket sale del ciclo y no se recuerda más.
                ult = _ultimo_aviso_confirmacion(fu)
                if (ult and en_horario_atencion(cfg)
                        and ult.date() < _ahora_local(cfg).date()
                        and _puede_recordar(fu, t["id"], tecs)):
                    triage.recordar_confirmacion(t["id"])
    return anuncios
