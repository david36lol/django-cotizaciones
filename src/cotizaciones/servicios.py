"""Operaciones que un proyecto debería usar en lugar de tocar los modelos a mano."""

from django.db import transaction

from .calculo import a_decimal
from .excepciones import CotizacionError
from .models import Cotizacion, Linea
from .signals import estado_cambiado

Estado = Cotizacion.Estado

TRANSICIONES = {
    Estado.BORRADOR: {Estado.ENVIADA, Estado.APROBADA},
    Estado.ENVIADA: {Estado.BORRADOR, Estado.APROBADA, Estado.RECHAZADA},
    Estado.APROBADA: {Estado.ANULADA},
    Estado.RECHAZADA: {Estado.BORRADOR},
    Estado.ANULADA: set(),
}

CAMPOS_LINEA = {"descripcion", "cantidad", "unidad", "precio_unitario"}


@transaction.atomic
def crear_cotizacion(emisor, lineas, **datos):
    """
    Crea un borrador con sus líneas y calcula los importes.

    ``lineas`` es una lista de diccionarios con ``descripcion``, ``precio_unitario``
    y, si hace falta, ``cantidad`` y ``unidad``. ``datos`` son los demás campos de la
    cotización. No acepta importes ya calculados: siempre los calcula el servidor.
    """
    _rechazar_calculados(datos)
    if "descuento" in datos:
        datos["descuento"] = a_decimal(datos["descuento"], "Descuento")
    cotizacion = Cotizacion(emisor=emisor, **datos)
    cotizacion.full_clean(exclude=["emisor"], validate_constraints=False)
    cotizacion.save()
    _guardar_lineas(cotizacion, lineas)
    cotizacion.recalcular()
    return cotizacion


@transaction.atomic
def reemplazar_lineas(cotizacion, lineas):
    """Cambia las líneas de un borrador. Si algo falla, conserva las anteriores."""
    if not _bloquear(cotizacion).editable:
        raise CotizacionError("Solo se puede modificar una cotización en borrador.")
    cotizacion.lineas.all().delete()
    _guardar_lineas(cotizacion, lineas)
    cotizacion.recalcular()
    return cotizacion


@transaction.atomic
def cambiar_estado(cotizacion, nuevo, *, usuario=None, motivo=""):
    """Cambia el estado si la transición está permitida. Anular exige un motivo."""
    try:
        nuevo = Estado(nuevo)
    except ValueError:
        raise CotizacionError(f"«{nuevo}» no es un estado válido.") from None
    actual = _bloquear(cotizacion)
    anterior = Estado(actual.estado)
    if nuevo not in TRANSICIONES[anterior]:
        raise CotizacionError(
            f"No se puede pasar de «{anterior.label}» a «{nuevo.label}»."
        )
    if nuevo in (Estado.ENVIADA, Estado.APROBADA) and not actual.lineas.exists():
        raise CotizacionError("La cotización no tiene líneas.")
    motivo = motivo.strip()
    if nuevo == Estado.ANULADA:
        if not motivo:
            raise CotizacionError("Indica el motivo de la anulación.")
        if len(motivo) > 300:
            raise CotizacionError("El motivo admite 300 caracteres como máximo.")
        cotizacion.motivo_anulacion = motivo
    cotizacion.estado = nuevo
    cotizacion.save(update_fields=["estado", "motivo_anulacion", "modificada"])
    transaction.on_commit(
        lambda: estado_cambiado.send(
            sender=Cotizacion,
            cotizacion=cotizacion,
            anterior=anterior,
            nuevo=nuevo,
            usuario=usuario,
        )
    )
    return cotizacion


def _bloquear(cotizacion):
    """Lee el estado real de la base: el objeto recibido puede estar desactualizado."""
    actual = Cotizacion.objects.select_for_update().get(pk=cotizacion.pk)
    cotizacion.estado = actual.estado
    cotizacion.motivo_anulacion = actual.motivo_anulacion
    return actual


def _rechazar_calculados(datos):
    prohibidos = {"numero", "estado", "subtotal", "impuesto", "total"} & set(datos)
    if prohibidos:
        raise CotizacionError(
            "Estos campos los calcula el sistema: " + ", ".join(sorted(prohibidos))
        )


def _guardar_lineas(cotizacion, lineas):
    lineas = list(lineas)
    if not lineas:
        raise CotizacionError("Agrega al menos una línea.")
    for posicion, datos in enumerate(lineas, start=1):
        if sobran := set(datos) - CAMPOS_LINEA:
            raise CotizacionError(
                f"Línea {posicion}: campos no admitidos: {', '.join(sorted(sobran))}"
            )
        valores = dict(datos)
        for campo in ("cantidad", "precio_unitario"):
            if campo in valores:
                valores[campo] = a_decimal(
                    valores[campo], f"Línea {posicion}, {campo.replace('_', ' ')}"
                )
        linea = Linea(cotizacion=cotizacion, **valores)
        linea.full_clean(exclude=["cotizacion"])
        linea.save()
