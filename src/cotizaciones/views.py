from django.contrib.auth.mixins import PermissionRequiredMixin
from django.views.generic import DetailView

from .models import Cotizacion


class ImprimirCotizacion(PermissionRequiredMixin, DetailView):
    """
    Documento listo para imprimir o guardar como PDF desde el navegador.

    Muestra cualquier cotización a quien tenga el permiso ``view_cotizacion``. Si tu
    proyecto maneja varias empresas, hereda de esta vista y filtra ``get_queryset()``.
    """

    permission_required = "cotizaciones.view_cotizacion"
    template_name = "cotizaciones/imprimir.html"
    context_object_name = "cotizacion"
    queryset = Cotizacion.objects.select_related("emisor").prefetch_related("lineas")
