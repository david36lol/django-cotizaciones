from django.urls import path

from .views import ImprimirCotizacion

app_name = "cotizaciones"

urlpatterns = [
    path("<int:pk>/imprimir/", ImprimirCotizacion.as_view(), name="imprimir"),
]
