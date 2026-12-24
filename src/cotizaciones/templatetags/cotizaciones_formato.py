from decimal import Decimal

from django import template
from django.utils.formats import number_format

register = template.Library()


@register.filter
def importe(valor):
    """1207.5 → 1,207.50, con los separadores del idioma activo."""
    return number_format(valor, decimal_pos=2, force_grouping=True)


@register.filter
def cantidad(valor):
    """2.00 → 2 y 3.50 → 3.5: quita los ceros que no aportan nada."""
    texto = f"{Decimal(valor):f}"
    if "." in texto:
        texto = texto.rstrip("0").rstrip(".")
    return number_format(Decimal(texto), force_grouping=True)
