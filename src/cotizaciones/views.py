from django.contrib.auth.mixins import PermissionRequiredMixin
from django.views.generic import DetailView

from . import plantillas
from .models import Cotizacion, OrdenTrabajo


class ImprimirCotizacion(PermissionRequiredMixin, DetailView):
    """
    Documento listo para imprimir o guardar como PDF desde el navegador.

    Usa la plantilla del emisor. Con ``?plantilla=carta`` se ve con otra sin guardarla.

    Muestra cualquier cotización a quien tenga el permiso ``view_cotizacion``. Si tu
    proyecto maneja varias empresas, hereda de esta vista y filtra ``get_queryset()``.
    """

    permission_required = "cotizaciones.view_cotizacion"
    context_object_name = "cotizacion"
    queryset = Cotizacion.objects.select_related("emisor").prefetch_related("lineas")

    def get_template_names(self):
        if self.template_name:
            return [self.template_name]
        pedida = self.request.GET.get("plantilla")
        return [plantillas.ruta(pedida, self.object.emisor.plantilla)]


class ImprimirOrden(PermissionRequiredMixin, DetailView):
    """
    Orden de trabajo sin precios, con espacio para la conformidad del cliente.

    Exige el permiso ``view_ordentrabajo``. Como en ``ImprimirCotizacion``, filtra
    ``get_queryset()`` si tu proyecto maneja varias empresas.
    """

    permission_required = "cotizaciones.view_ordentrabajo"
    context_object_name = "orden"
    template_name = "cotizaciones/orden.html"
    queryset = OrdenTrabajo.objects.select_related(
        "cotizacion__emisor"
    ).prefetch_related("lineas")

    def get_context_data(self, **kwargs):
        # la plantilla base toma el emisor de la cotización
        return super().get_context_data(cotizacion=self.object.cotizacion, **kwargs)
