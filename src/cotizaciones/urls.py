from django.urls import path

from .views import ImprimirCotizacion, ImprimirOrden

app_name = "cotizaciones"

urlpatterns = [
    path("<int:pk>/imprimir/", ImprimirCotizacion.as_view(), name="imprimir"),
    path("ordenes/<int:pk>/imprimir/", ImprimirOrden.as_view(), name="imprimir_orden"),
]
