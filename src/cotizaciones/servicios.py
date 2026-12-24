"""Operaciones que un proyecto debería usar en lugar de tocar los modelos a mano."""

from django.db import transaction
from django.utils import timezone

from .calculo import a_decimal
from .excepciones import CotizacionError
from .models import Cotizacion, Linea, LineaOrden, OrdenTrabajo
from .signals import estado_cambiado, orden_cambiada

Estado = Cotizacion.Estado
EstadoOrden = OrdenTrabajo.Estado

TRANSICIONES = {
    Estado.BORRADOR: {Estado.ENVIADA, Estado.APROBADA},
    Estado.ENVIADA: {Estado.BORRADOR, Estado.APROBADA, Estado.RECHAZADA},
    Estado.APROBADA: {Estado.ANULADA},
    Estado.RECHAZADA: {Estado.BORRADOR},
    Estado.ANULADA: set(),
}

TRANSICIONES_ORDEN = {
    EstadoOrden.PROGRAMADA: {EstadoOrden.EN_PROCESO, EstadoOrden.CANCELADA},
    EstadoOrden.EN_PROCESO: {
        EstadoOrden.PAUSADA,
        EstadoOrden.FINALIZADA,
        EstadoOrden.CANCELADA,
    },
    EstadoOrden.PAUSADA: {EstadoOrden.EN_PROCESO, EstadoOrden.CANCELADA},
    EstadoOrden.FINALIZADA: set(),
    EstadoOrden.CANCELADA: set(),
}

CAMPOS_ORDEN = {
    "prioridad",
    "direccion",
    "contacto",
    "responsable",
    "inicio_previsto",
    "fin_previsto",
    "observaciones",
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
    if nuevo == Estado.ANULADA:
        motivo = _leer_motivo(motivo)
        en_marcha = actual.ordenes.filter(estado__in=OrdenTrabajo.EN_MARCHA).first()
        if en_marcha:
            raise CotizacionError(
                f"Antes de anularla, finaliza o cancela la orden {en_marcha}."
            )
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


@transaction.atomic
def crear_orden(cotizacion, **datos):
    """
    Crea la orden de trabajo de una cotización aprobada, sin precios.

    ``datos`` completa o cambia lo copiado: ``responsable``, ``prioridad``,
    ``inicio_previsto``, ``fin_previsto``, ``direccion``, ``contacto`` y
    ``observaciones``. Solo puede haber una orden sin cancelar por cotización.
    """
    if sobran := set(datos) - CAMPOS_ORDEN:
        raise CotizacionError(f"Campos no admitidos: {', '.join(sorted(sobran))}")
    # con la cotización bloqueada, nadie puede anularla ni crearle otra orden
    actual = Cotizacion.objects.select_for_update().get(pk=cotizacion.pk)
    if actual.estado != Estado.APROBADA:
        raise CotizacionError("Solo una cotización aprobada puede tener orden.")
    vigente = actual.ordenes.exclude(estado=EstadoOrden.CANCELADA).first()
    if vigente:
        raise CotizacionError(f"La cotización ya tiene la orden {vigente}.")
    orden = OrdenTrabajo(
        cotizacion=actual,
        emisor=actual.emisor,
        cliente_nombre=actual.cliente_nombre,
        cliente_documento=actual.cliente_documento,
        **{
            "direccion": actual.cliente_direccion,
            "contacto": actual.cliente_contacto,
            **datos,
        },
    )
    orden.full_clean(validate_constraints=False)
    orden.save()
    LineaOrden.objects.bulk_create(
        LineaOrden(
            orden=orden,
            descripcion=linea.descripcion,
            cantidad=linea.cantidad,
            unidad=linea.unidad,
        )
        for linea in actual.lineas.all()
    )
    return orden


@transaction.atomic
def cambiar_estado_orden(orden, nuevo, *, usuario=None, motivo="", notas=""):
    """
    Cambia el estado de la orden si la transición está permitida.

    Anota la fecha real al empezar y al finalizar. Cancelar exige un ``motivo``;
    ``notas`` se guarda como notas de cierre al finalizar.
    """
    try:
        nuevo = EstadoOrden(nuevo)
    except ValueError:
        raise CotizacionError(f"«{nuevo}» no es un estado válido.") from None
    actual = OrdenTrabajo.objects.select_for_update().get(pk=orden.pk)
    anterior = EstadoOrden(actual.estado)
    if nuevo not in TRANSICIONES_ORDEN[anterior]:
        raise CotizacionError(
            f"No se puede pasar de «{anterior.label}» a «{nuevo.label}»."
        )
    cambios = {"estado": nuevo}
    if nuevo == EstadoOrden.EN_PROCESO and actual.inicio_real is None:
        cambios["inicio_real"] = timezone.now()
    elif nuevo == EstadoOrden.FINALIZADA:
        cambios["fin_real"] = timezone.now()
        if notas.strip():
            cambios["notas_cierre"] = notas.strip()
    elif nuevo == EstadoOrden.CANCELADA:
        cambios["motivo_cancelacion"] = _leer_motivo(motivo)
    for campo, valor in cambios.items():
        setattr(actual, campo, valor)
    actual.save(update_fields=[*cambios, "modificada"])
    # el objeto recibido queda al día con lo que hay en la base
    orden.refresh_from_db()
    transaction.on_commit(
        lambda: orden_cambiada.send(
            sender=OrdenTrabajo,
            orden=orden,
            anterior=anterior,
            nuevo=nuevo,
            usuario=usuario,
        )
    )
    return orden


def _leer_motivo(motivo):
    motivo = motivo.strip()
    if not motivo:
        raise CotizacionError("Indica el motivo.")
    if len(motivo) > 300:
        raise CotizacionError("El motivo admite 300 caracteres como máximo.")
    return motivo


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
