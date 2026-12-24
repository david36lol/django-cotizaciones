import datetime

from django.conf import settings
from django.db import transaction
from django.utils import timezone


def hoy():
    """Fecha local del proyecto: el año cambia a medianoche local, no en UTC."""
    return timezone.localdate() if settings.USE_TZ else datetime.date.today()


def generar_numero(emisor, using=None):
    """
    Siguiente número del emisor (``COT-0001-2026``). Vuelve a 1 cada año.

    Bloquea la fila del emisor para que dos cotizaciones simultáneas no reciban el
    mismo número. Llámala en la misma transacción que guarda la cotización: si esa
    transacción falla, el número queda libre.
    """
    from .models import Cotizacion, Emisor

    emisores = Emisor.objects.using(using) if using else Emisor.objects
    using = emisores.db
    if not transaction.get_connection(using).in_atomic_block:
        raise transaction.TransactionManagementError(
            "generar_numero() debe llamarse dentro de transaction.atomic()."
        )
    actual = emisores.select_for_update().get(pk=emisor.pk)
    anio = hoy().year
    correlativo = actual.correlativo if actual.correlativo_anio in (None, anio) else 1
    usados = Cotizacion.objects.using(using).filter(emisor_id=actual.pk)
    while True:
        numero = f"{actual.prefijo}-{correlativo:04d}-{anio}"
        if not usados.filter(numero=numero).exists():
            break
        correlativo += 1
    actual.correlativo = emisor.correlativo = correlativo + 1
    actual.correlativo_anio = emisor.correlativo_anio = anio
    actual.save(using=using, update_fields=["correlativo", "correlativo_anio"])
    return numero
