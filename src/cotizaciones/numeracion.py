import datetime

from django.conf import settings
from django.db import transaction
from django.utils import timezone


def hoy():
    """Fecha local del proyecto: el año cambia a medianoche local, no en UTC."""
    return timezone.localdate() if settings.USE_TZ else datetime.date.today()


def generar_numero(emisor, using=None):
    """
    Siguiente número de cotización (``COT-0001-2026``). Vuelve a 1 cada año.

    Bloquea la fila del emisor para que dos cotizaciones simultáneas no reciban el
    mismo número. Llámala en la misma transacción que guarda la cotización: si esa
    transacción falla, el número queda libre.
    """
    from .models import Cotizacion

    return _siguiente(emisor, Cotizacion, "prefijo", "correlativo", using)


def generar_numero_orden(emisor, using=None):
    """Igual que ``generar_numero``, para órdenes de trabajo (``OT-0001-2026``)."""
    from .models import OrdenTrabajo

    return _siguiente(emisor, OrdenTrabajo, "prefijo_orden", "correlativo_orden", using)


def _siguiente(emisor, modelo, campo_prefijo, campo, using):
    from .models import Emisor

    campo_anio = f"{campo}_anio"
    emisores = Emisor.objects.using(using) if using else Emisor.objects
    using = emisores.db
    if not transaction.get_connection(using).in_atomic_block:
        raise transaction.TransactionManagementError(
            "La numeración debe generarse dentro de transaction.atomic()."
        )
    actual = emisores.select_for_update().get(pk=emisor.pk)
    anio = hoy().year
    mismo_anio = getattr(actual, campo_anio) in (None, anio)
    correlativo = getattr(actual, campo) if mismo_anio else 1
    prefijo = getattr(actual, campo_prefijo)
    usados = modelo.objects.using(using).filter(emisor_id=actual.pk)
    while True:
        numero = f"{prefijo}-{correlativo:04d}-{anio}"
        if not usados.filter(numero=numero).exists():
            break
        correlativo += 1
    for objeto in (actual, emisor):
        setattr(objeto, campo, correlativo + 1)
        setattr(objeto, campo_anio, anio)
    actual.save(using=using, update_fields=[campo, campo_anio])
    return numero
