"""Diseños del documento imprimible."""

from django.conf import settings

POR_DEFECTO = "clasica"

INCLUIDAS = {
    "clasica": ("Clásica", "cotizaciones/plantillas/clasica.html"),
    "corporativa": ("Corporativa", "cotizaciones/plantillas/corporativa.html"),
    "carta": ("Carta formal", "cotizaciones/plantillas/carta.html"),
    "ejecutiva": ("Ejecutiva", "cotizaciones/plantillas/ejecutiva.html"),
}


def disponibles():
    """Las incluidas más las del ajuste ``COTIZACIONES_PLANTILLAS`` del proyecto."""
    return {**INCLUIDAS, **getattr(settings, "COTIZACIONES_PLANTILLAS", {})}


def opciones():
    return [(clave, nombre) for clave, (nombre, _) in disponibles().items()]


def ruta(*claves):
    """Archivo de la primera clave que exista, o el de la plantilla por defecto."""
    plantillas = disponibles()
    clave = next((c for c in claves if c in plantillas), POR_DEFECTO)
    return plantillas[clave][1]
