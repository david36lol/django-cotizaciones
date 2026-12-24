from django.contrib.auth.mixins import PermissionRequiredMixin
from django.views.generic import DetailView

from . import plantillas
from .models import Cotizacion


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
