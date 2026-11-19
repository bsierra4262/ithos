#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Correo de ITHOS: avisos por email al que abrió el ticket, con copia a soporte.

POR QUÉ (pedido de Brian, 19-nov-2026). El cliente no entra a la mesa de ayuda a mirar si su ticket
se resolvió: se entera cuando alguien le escribe. Con el correo le llega a su casilla —la de su
perfil de la mesa de ayuda— y soporte@ queda en copia, así todo el equipo ve lo mismo que el cliente.

CONFIG (`correo` en clientes.json; la contraseña de aplicación se guarda CIFRADA como los demás
secretos):
    {"remitente": "ithos@intellihelp.tech", "clave_app": "...",
     "copia": ["soporte@intellihelp.tech", "RRHHCM@srt.gob.ar", "MPisani@srt.gob.ar",
               "LPuchetta@srt.gob.ar"],
     "solo_a": "bsierra@intellihelp.tech"}

`solo_a` es el MODO PRUEBA: si está, TODO va sólo a esa dirección, sin copia, y el asunto dice a
quién le habría llegado. Se saca cuando los textos están aprobados. Sin `remitente` o sin clave,
no se manda nada (y no es un error: es que el correo no está configurado).
"""

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid

log = logging.getLogger("ithos.correo")

SERVIDOR, PUERTO = "smtp.gmail.com", 587          # Google Workspace de intellihelp.tech


def configurado(cfg):
    """True si hay remitente y contraseña de aplicación."""
    cfg = cfg or {}
    return bool(cfg.get("remitente") and cfg.get("clave_app"))


def destinos(cfg, para):
    """(para, copia, aviso_de_prueba). En modo prueba todo va a `solo_a`, sin copia."""
    cfg = cfg or {}
    copia = cfg.get("copia") or []
    if isinstance(copia, str):                     # una sola dirección, o varias separadas por coma
        copia = copia.split(",")
    vistos = {str(para or "").lower()}
    copia = [c.strip() for c in copia
             if c.strip() and not (c.strip().lower() in vistos or vistos.add(c.strip().lower()))]
    if cfg.get("solo_a"):
        return cfg["solo_a"], [], f"[PRUEBA · iría a {para or 'sin correo en el perfil'}" \
                                 f"{' con copia a ' + ', '.join(copia) if copia else ''}] "
    return para, copia, ""


def enviar(cfg, para, asunto, texto, html=None):
    """Manda el correo. Devuelve True si el servidor lo aceptó. NO FATAL: un correo que no sale
    no puede trabar el ciclo de los tickets; se registra y se sigue."""
    if not configurado(cfg):
        return False
    para, copia, prueba = destinos(cfg, para)
    if not para:
        log.info("Correo sin destinatario (el perfil no tiene email): %s", asunto)
        return False
    m = EmailMessage()
    m["From"] = formataddr(("ITHOS · Soporte ITH", cfg["remitente"]))
    m["To"] = para
    if copia:
        m["Cc"] = ", ".join(copia)
    # Se responde a ITHOS (y con «responder a todos», también a soporte, que va en copia).
    m["Reply-To"] = cfg["remitente"]
    m["Subject"] = prueba + asunto
    m["Message-ID"] = make_msgid(domain=cfg["remitente"].split("@")[-1])
    # Lo que los filtros de correo (Microsoft 365 / Outlook, Trend Micro en SRT) esperan de un
    # correo legítimo: fecha, y que se declare como automático (RFC 3834) para que no lo tomen por
    # una conversación falsa ni le contesten con autorrespuestas.
    m["Date"] = formatdate(localtime=True)
    m["Auto-Submitted"] = "auto-generated"
    m.set_content(texto)
    if html:
        m.add_alternative(html, subtype="html")
    try:
        with smtplib.SMTP(SERVIDOR, PUERTO, timeout=30) as s:
            s.starttls(context=ssl.create_default_context())
            s.login(cfg["remitente"], str(cfg["clave_app"]).replace(" ", ""))
            s.send_message(m)
        return True
    except Exception as e:  # noqa: BLE001
        log.warning("No pude mandar el correo «%s» a %s: %s", asunto, para, str(e)[:160])
        return False
