#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TODO lo que ITHOS escribe en un ticket, y los MARCADORES con los que después lo reconoce.

Está junto a propósito: son los textos que lee el cliente y el técnico, los que más se ajustan, y
cada uno lleva adentro una frase estable que el ciclo usa para saber qué se pidió y si ya se pidió.
Si se cambia un texto hay que conservar esa frase, o el ciclo deja de reconocerlo.
"""

import os
import re
import sys

_AQUI = os.path.dirname(os.path.abspath(__file__))
if _AQUI not in sys.path:
    sys.path.insert(0, _AQUI)
from equipo import NOMBRES   # noqa: E402

# Firmas estables (subcadenas) de los textos de `pedir_confirmacion` y `recordar_confirmacion`.
# Si se cambian esos textos, mantener estas subcadenas dentro para que la detección siga andando.
_MARCA_CONFIRMACION = "su solicitud fue resuelta"
_MARCA_RECORDATORIO = "le recordamos que su ticket figura como resuelto"
# Marcador estable de que ITHOS le PIDIÓ ALGO AL CLIENTE y espera su respuesta. Cubre los DOS casos
# en que el ticket queda EN ESPERA por el cliente: (a) falta un DATO que le pedimos en la primera
# respuesta, y (b) tiene que CONFIRMAR/COORDINAR algo para que podamos avanzar. En los dos casos el
# ciclo le recuerda una vez por día hábil hasta que responda (y el SLA queda pausado en 'En espera').
_MARCA_ESPERA_CLIENTE = "a la espera de su respuesta"
# El MISMO hecho —el ticket espera al cliente— pero cuando quien le pidió algo fue EL TÉCNICO, con
# su propio comentario. ITHOS entonces NO le escribe nada al cliente (el pedido del técnico ya está,
# y repetirlo con otras palabras quedaba poco profesional: ticket #826); sólo deja esta nota INTERNA
# y pasa el ticket a En espera. La nota existe para que el ciclo sepa que la pelota es del cliente:
# sin ella se perderían los recordatorios por día hábil y, tras un reinicio, el pedido del mismo
# comentario se volvería a procesar.
_MARCA_PEDIDO_TECNICO = "queda a la espera de lo que pidió el técnico"
# El CLIENTE contestó, pero lo que dijo deja la pelota de SU lado: lo está gestionando él, alguien de
# su organización o un tercero («informamos a la gente de Meta, estamos esperando la respuesta»,
# #884). Nota INTERNA: registra que el ticket sigue En espera a propósito, para que el ciclo no lo
# vuelva a pasar a En curso por esa misma respuesta (ni tras un reinicio).
_MARCA_GESTIONA_CLIENTE = "el cliente lo está gestionando de su lado"
_MARCA_PROCEDIMIENTO = "documentá paso a paso"   # nota interna que pide el procedimiento
_MARCA_RECORDATORIO_ESPERA = "le recordamos que su ticket está a la espera"
_MARCA_ESCALADA_ESPERA = "sigue sin respuesta del cliente"
_MARCA_SIN_ATENDER = "el cliente respondió y todavía no le contestamos"
_DIAS_HABILES_ESCALADA = 5        # días HÁBILES sin respuesta -> avisar al TÉCNICO ASIGNADO
_HORAS_SIN_ATENDER = 2            # horas HÁBILES sin contestarle al cliente -> avisar al técnico
# TODOS los recordatorios al cliente (espera por datos, espera por confirmación y confirmación de un
# ticket resuelto) salen UNO POR DÍA HÁBIL y SIEMPRE dentro del horario de atención del cliente
# (default Lun-Vie 09:00-18:00 en SU zona, `en_horario_atencion`): a la misma hora, nunca de noche
# ni un fin de semana. La hora es la de apertura: el primer ciclo del día que cae en horario.
_CIERRE_ESPERA = " Quedamos a la espera de su respuesta. Soporte ITH."
# Firma estable del pedido de EVIDENCIA (ver `texto_pedido_evidencia`). El ciclo la usa para que el
# recordatorio le hable de "la información que le solicitamos" y no de una confirmación.
_MARCA_EVIDENCIA = "necesitamos la evidencia del caso"
# ¿El ticket es de fichaje / control de acceso? Decide qué evidencia se pide.
_RE_FICHAJE = re.compile(r"fich|terminal|molinete|biom[eé]tric|legajo|huella|rostro|reconoc|acceso",
                         re.I)


def texto_pedido_evidencia(nombre="", asunto=""):
    """Lo que ITHOS le contesta al cliente cuando dice que algo que dimos por RESUELTO sigue fallando.

    POR QUÉ (ticket #849). El técnico resolvió el problema de raíz —la persona no estaba
    sincronizada en la terminal—, el cliente contestó "No puede fichar aún" y nada más. Sin pruebas,
    reabrir es volver a revisar a ciegas algo que ya se revisó. Se le pide lo concreto: la imagen
    del error, en qué equipo pasó y cuándo. Así se diagnostica lo que de verdad ocurrió (otra
    terminal, el otro lado del molinete, un intento anterior al arreglo) y queda el respaldo de que
    el caso se trabajó bien."""
    saludo = f"Hola {nombre}, " if nombre else "Hola, "
    if _RE_FICHAJE.search(asunto or ""):
        pedidos = ("una foto o un video de la terminal en el momento en que la persona intenta "
                   "fichar, donde se vea el mensaje de error",
                   "en qué terminal fue (sede y ubicación del equipo) y de qué lado del molinete: "
                   "entrada o salida",
                   "la fecha y la hora aproximada del intento")
    else:
        pedidos = ("una captura de pantalla o un video donde se vea el error",
                   "en qué equipo o sistema ocurre y qué se estaba haciendo en ese momento",
                   "la fecha y la hora aproximada en que pasó")
    lista = " ".join(f"{i}) {p.capitalize()}." for i, p in enumerate(pedidos, 1))
    return (f"{saludo}nos indican que el inconveniente continúa. Para revisarlo "
            f"{_MARCA_EVIDENCIA}: {lista} Con eso lo analizamos y le respondemos."
            f"{_CIERRE_ESPERA}")

_ALCANCE_TXT = {
    "individual": "afecta al fichaje de UNA persona",
    "grupo": "afecta a VARIAS personas identificadas",
    "equipo": "hay un equipo caído: nadie ficha por ahí, aunque la sede tiene otro",
    "sede": "la SEDE se quedó sin fichaje: NADIE puede fichar ahí",
    "masivo": "afecta a varias sedes o al sistema completo",
}

# El modelo suele despedirse con su propia fórmula ("Quedo a la espera de tu respuesta. Soporte
# ITH"). Si sólo buscáramos el texto exacto del marcador, esa despedida no coincide y el cierre se
# agrega igual: el cliente termina leyendo la misma frase dos veces seguidas. Se reconoce cualquier
# variante (quedo/quedamos, tu/su, aguardo…) y se REEMPLAZA por la canónica, que es la que el ciclo
# necesita para saber que el ticket espera al cliente.
_RE_DESPEDIDA_ESPERA = re.compile(
    r"\s*(?:qued(?:o|amos)|estar(?:é|emos)|aguard(?:o|amos))\s+"
    r"(?:atentos?\s+)?a\s+la\s+espera\s+de\s+(?:tu|su|la)\s+"
    r"(?:respuesta|confirmaci[oó]n|respuesta\s+o\s+confirmaci[oó]n)\s*\.?"
    r"(?:\s*(?:atentamente\s*,?\s*)?(?:soporte\s+ith|saludos)\s*\.?)?\s*$",
    re.I)
# La firma del final ("Gracias, Soporte ITH", "Saludos, Soporte ITH", o el "Soporte ITH" solo).
# El cierre que agregamos ya termina firmado, así que sin sacar esto el cliente lee la firma DOS
# veces seguidas — que es exactamente lo que estaba pasando.
_RE_FIRMA_FINAL = re.compile(
    r"\s*(?:(?:muchas\s+)?gracias|saludos(?:\s+cordiales)?|atentamente|"
    r"desde\s+ya\s+(?:muchas\s+)?gracias)?\s*[,.;]?\s*(?:soporte\s+ith)\s*\.?\s*$", re.I)


def _nota_alcance(a, correcciones):
    """Nota PRIVADA que explica al técnico por qué el ticket entra con esa prioridad y en sus
    manos. Sale sólo cuando hubo que corregir la clasificación."""
    alc = a.get("alcance", "individual")
    visita = ("" if not a.get("requiere_visita") else
              " Hay que ir al lugar: se le pidió al cliente que confirme qué día y en qué franja "
              "horaria podemos pasar, así que el ticket queda EN ESPERA de esa coordinación (se le "
              "recuerda una vez por día hábil).")
    return ("Nota interna (el cliente no la ve): por lo que dice el ticket, "
            f"{_ALCANCE_TXT.get(alc, alc)}. Queda con prioridad {a.get('prioridad')} y asignado a "
            f"{NOMBRES.get(a.get('responsable'), a.get('responsable'))}.{visita} Ajustes "
            "aplicados: " + "; ".join(correcciones) + ".")


def _nota_respuesta_fuera_horario(dt, motivo=""):
    """Nota PRIVADA: el cliente respondió fuera del horario, así que el ticket espera al lunes en
    vez de dejar corriendo el SLA. El cliente NO ve esto."""
    cuando = dt.strftime("%d/%m a las %H:%M") if dt else "el próximo día hábil"
    extra = f" Dijo: «{motivo.strip()[:200]}»." if motivo else ""
    return ("Nota interna (el cliente no la ve): el cliente respondió FUERA del horario de atención."
            + extra + " Para que el SLA no corra de noche ni un fin de semana contra un equipo que "
            f"no está trabajando, el ticket queda EN ESPERA y vuelve solo a EN CURSO {cuando}. "
            "No hace falta hacer nada: se reabre automáticamente.")


def _nota_sin_atender(desde, horas):
    """Nota PRIVADA de supervisión: el cliente contestó y el técnico no respondió."""
    cuando = desde.strftime("%d/%m a las %H:%M") if desde else "hace un rato"
    return (f"Nota interna (el cliente no la ve): {_MARCA_SIN_ATENDER}. Respondió el {cuando} y ya "
            f"pasaron {horas} horas hábiles sin que le contestemos. Es un ticket con la pelota de "
            "nuestro lado: respondele o dejá asentado qué se está haciendo, para que no quede "
            "esperando sin noticias.")


def _nota_interna_horario(dt):
    """Nota PRIVADA (solo técnicos) avisando que el ticket entró fuera de horario y cuándo reabre solo.
    El CLIENTE NO ve esto: solo ve la respuesta profesional normal (sin avisos de horario)."""
    cuando = dt.strftime("%d/%m a las %H:%M") if dt else "el próximo día hábil"
    return ("Nota interna (el cliente no la ve): el ticket ingresó FUERA del horario de atención, así "
            f"que queda EN ESPERA y se reabrirá solo (EN CURSO) {cuando}.")


def _con_cierre_espera(texto):
    """Deja la 1ª respuesta terminando con el cierre de ESPERA, UNA sola vez. Se usa cuando FALTA
    un dato del cliente: así el ciclo reconoce que el ticket espera SU respuesta y le recuerda una
    vez por día hábil, igual que con el pedido de confirmación."""
    t = (texto or "").strip()
    if _MARCA_ESPERA_CLIENTE in t.lower():
        return t
    t = _RE_DESPEDIDA_ESPERA.sub("", t).strip()      # sacamos la despedida propia del modelo
    t = _RE_FIRMA_FINAL.sub("", t).strip()           # y su firma: el cierre ya trae la nuestra
    return (t + _CIERRE_ESPERA).strip()


def _texto_recordatorio_espera(motivo):
    """Recordatorio PÚBLICO al cliente, según QUÉ estamos esperando ('datos' o 'confirmacion').
    Incluye a propósito el marcador de espera (_MARCA_ESPERA_CLIENTE) para que el propio ciclo lo
    reconozca como el último aviso, y el de RECORDATORIO para distinguirlo del pedido original."""
    if motivo == "datos":
        cuerpo = ("de la información que le solicitamos para poder avanzar. Cuando pueda, "
                  "respóndanos con ese dato y continuamos con la gestión.")
    else:
        cuerpo = ("de su confirmación para poder avanzar. Cuando pueda, respóndanos para "
                  "coordinar y continuamos con la gestión.")
    return f"{_MARCA_RECORDATORIO_ESPERA.capitalize()} {cuerpo}{_CIERRE_ESPERA}"


def _nota_escalada_espera(dias, motivo):
    que = ("la información que le pedimos" if motivo == "datos"
           else "el pedido de coordinación/confirmación")
    return ("Nota interna (el cliente no la ve): hace " + str(dias) + " días hábiles que este ticket "
            f"está EN ESPERA y sigue sin respuesta del cliente a {que}. Le mandamos un recordatorio "
            "por día hábil. Conviene contactarlo por otra vía (teléfono), posponerlo con fecha o "
            "cerrarlo si ya no corresponde.")


def frase_triage(res, t):
    return (f"Ticket número {t.get('id')} procesado. Prioridad {res['prioridad']}, "
            f"nivel {res['nivel']}. Asignado a {res['responsable_nombre']}. "
            f"Primera respuesta enviada.")


def mensaje_triage(res, t):
    return (f"✅ *Ticket #{t.get('id')} procesado por ITHOS*\n"
            f"Categoría: {res.get('categoria')} · Prioridad: {res['prioridad']} "
            f"({res['nivel']})\nAsignado a: {res['responsable_nombre']} (+ ITHOS)\n"
            f"Primera respuesta enviada.")


_NOTA_PEDIR_PROCEDIMIENTO = (
    "Nota interna (el cliente no la ve): para nuestra base de conocimiento, por favor documentá "
    "PASO A PASO qué hiciste para resolver este ticket (el procedimiento), no solo que quedó resuelto. "
    "Así queda el registro y nos sirve para resolver más rápido los casos futuros.")


# ============================== CORREOS AL CLIENTE ==============================
# Van al que ABRIÓ el ticket (el correo de su perfil), con copia a soporte (ver comun/correo.py).
# Tres momentos: se resolvió (pedimos que confirme), sigue sin confirmar, y sigue sin mandarnos lo
# que le pedimos. Se arman acá, junto con lo que ITHOS escribe en el ticket, para que el correo y
# el ticket digan lo mismo.

# El correo es sólo un AVISO: la respuesta va en el TICKET, que es donde ITHOS la lee y cierra el
# caso. Lo que se conteste por correo no lo procesa ITHOS (sólo le llega a soporte@, en copia).
# Redacción (pedido de Brian, 19-nov-2026): formal, breve y sin repetir. El pedido se dice UNA vez,
# el botón lleva al ticket y el pie sólo aclara que el mensaje es automático.
_AVISO_NO_RESPONDER = "Mensaje automático: las respuestas a este correo no se procesan."
_PEDIDO_CONFIRMAR = ("Para cerrar el caso, confirme la solución desde el ticket. Si el "
                     "inconveniente persiste, indíquelo allí y lo retomaremos.")


def correo_ticket(tipo, tid, titulo, nombre="", url="", desde=None, detalle=""):
    """(asunto, texto, html) del correo. `tipo`: 'resuelto', 'recordar_confirmacion' o
    'recordar_espera'. `desde`: fecha de la resolución (o del pedido, en la espera).
    `detalle`: lo que escribió el técnico (la resolución o lo que pidió)."""
    import html as _h
    saludo = f"Hola, {nombre}:" if nombre else "Hola:"
    caso = f"el ticket #{tid} «{titulo}»"
    fecha = desde.strftime("%d/%m/%Y") if desde else ""
    det = (detalle or "").strip()
    if len(det) > 1200:
        det = det[:1200].rsplit(" ", 1)[0] + "…"
    if tipo == "resuelto":
        asunto = f"Ticket #{tid} resuelto · {titulo}"
        cuerpo = f"Le informamos que {caso} fue resuelto."
        rotulo, pedido = "Resolución", _PEDIDO_CONFIRMAR
    elif tipo == "recordar_confirmacion":
        asunto = f"Ticket #{tid} · Confirmación pendiente · {titulo}"
        cuerpo = (f"Le recordamos que {caso} fue resuelto"
                  + (f" el {fecha}" if fecha else "") + " y su confirmación sigue pendiente.")
        rotulo, pedido = "Resolución", _PEDIDO_CONFIRMAR
    else:
        asunto = f"Ticket #{tid} · Respuesta pendiente · {titulo}"
        cuerpo = (f"Le recordamos que {caso} está a la espera de su respuesta"
                  + (f" desde el {fecha}" if fecha else "") + " para poder continuar.")
        rotulo = "Consulta pendiente"
        pedido = "Puede responder desde el ticket y continuaremos con la gestión."
    boton_txt = f"Responder ticket #{tid}"
    texto = "\n\n".join([saludo, cuerpo]
                        + ([f"{rotulo}:\n{det}"] if det else [])
                        + [pedido] + ([f"{boton_txt}: {url}"] if url else [])
                        + ["Saludos cordiales,\nSoporte ITH · INTELLIHELP", _AVISO_NO_RESPONDER])
    e = _h.escape
    cita = (f'<p style="margin:20px 0 6px;font-size:12px;letter-spacing:.06em;text-transform:'
            f'uppercase;color:#6b6478">{e(rotulo)}</p><div style="border-left:3px solid #663399;'
            f'padding:10px 14px;background:#f6f3fa;color:#161922;white-space:pre-wrap">{e(det)}</div>'
            if det else "")
    boton = (f'<p style="margin:24px 0"><a href="{e(url)}" style="background:#663399;color:#fff;'
             f'text-decoration:none;padding:10px 18px;border-radius:6px;display:inline-block">'
             f'{e(boton_txt)}</a></p>' if url else "")
    html = (
        '<div style="font-family:Saira,Segoe UI,Arial,sans-serif;font-size:15px;line-height:1.55;'
        'color:#161922;max-width:600px;margin:0 auto;padding:8px">'
        '<div style="border-bottom:3px solid #663399;padding-bottom:10px;margin-bottom:18px;'
        'font-weight:600;color:#663399;letter-spacing:.04em">SOPORTE ITH</div>'
        f'<p>{e(saludo)}</p><p>{e(cuerpo)}</p>{cita}'
        f'<p style="margin-top:20px">{e(pedido)}</p>{boton}'
        '<p style="color:#6b6478;font-size:13px;margin-top:28px">Saludos cordiales,<br>Soporte ITH · '
        'INTELLIHELP</p>'
        '<p style="color:#6b6478;font-size:12px;border-top:1px solid #e4dff0;padding-top:12px;'
        f'margin-top:24px">{e(_AVISO_NO_RESPONDER)}</p></div>')
    return asunto, texto, html


