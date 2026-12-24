"""Cálculo de importes. No depende de Django ni de la base de datos."""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .excepciones import CotizacionError

CENTIMO = Decimal("0.01")
MAXIMO = Decimal("9999999999.99")


def a_decimal(valor, nombre="valor"):
    """Convierte texto, enteros o Decimal. Rechaza float porque pierde céntimos."""
    if isinstance(valor, (float, bool)):
        raise CotizacionError(
            f"{nombre}: usa Decimal o texto, no {type(valor).__name__}."
        )
    try:
        numero = Decimal(valor)
    except (InvalidOperation, TypeError, ValueError):
        raise CotizacionError(f"{nombre}: «{valor}» no es un número válido.") from None
    if not numero.is_finite():
        raise CotizacionError(f"{nombre}: «{valor}» no es un número válido.")
    return numero


def redondear(numero):
    if abs(numero) > MAXIMO:
        raise CotizacionError("El importe es demasiado grande.")
    return numero.quantize(CENTIMO, rounding=ROUND_HALF_UP)


def importe_linea(cantidad, precio_unitario):
    cantidad = a_decimal(cantidad, "Cantidad")
    precio_unitario = a_decimal(precio_unitario, "Precio unitario")
    if cantidad <= 0:
        raise CotizacionError("La cantidad debe ser mayor que cero.")
    if precio_unitario < 0:
        raise CotizacionError("El precio unitario no puede ser negativo.")
    return redondear(cantidad * precio_unitario)


@dataclass(frozen=True)
class Totales:
    subtotal: Decimal
    descuento: Decimal
    base: Decimal
    impuesto: Decimal
    total: Decimal


def calcular_totales(lineas, tasa=0, descuento=0):
    """
    Totales de una cotización.

    ``lineas`` es una lista de pares ``(cantidad, precio_unitario)`` sin impuesto,
    ``tasa`` un porcentaje (18 = 18 %) y ``descuento`` un monto que se resta antes
    del impuesto.
    """
    tasa = a_decimal(tasa, "Tasa")
    descuento = redondear(a_decimal(descuento, "Descuento"))
    if not 0 <= tasa <= 100:
        raise CotizacionError("La tasa debe estar entre 0 y 100.")
    subtotal = redondear(sum((importe_linea(c, p) for c, p in lineas), Decimal(0)))
    if descuento < 0:
        raise CotizacionError("El descuento no puede ser negativo.")
    if descuento > subtotal:
        raise CotizacionError("El descuento no puede superar el subtotal.")
    base = subtotal - descuento
    impuesto = redondear(base * tasa / 100)
    return Totales(subtotal, descuento, base, impuesto, redondear(base + impuesto))
