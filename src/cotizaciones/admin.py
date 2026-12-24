from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.forms.models import BaseInlineFormSet
from django.urls import NoReverseMatch, reverse
from django.utils.html import format_html

from .calculo import calcular_totales
from .excepciones import CotizacionError
from .models import Cotizacion, Emisor, Linea
from .servicios import cambiar_estado


@admin.register(Emisor)
class EmisorAdmin(admin.ModelAdmin):
    list_display = ["nombre", "documento", "prefijo", "correlativo"]
    search_fields = ["nombre", "documento"]


class LineaFormSet(BaseInlineFormSet):
    def clean(self):
        """Comprueba los importes antes de guardar para avisar en el formulario."""
        super().clean()
        if any(self.errors):
            return
        lineas = [
            (f.cleaned_data["cantidad"], f.cleaned_data["precio_unitario"])
            for f in self.forms
            if f.cleaned_data and not f.cleaned_data.get("DELETE")
        ]
        try:
            # 100 % es la tasa más alta: si cabe con ella, cabe con cualquiera
            calcular_totales(lineas, tasa=100, descuento=self.instance.descuento or 0)
        except CotizacionError as error:
            raise ValidationError(str(error)) from error


class LineaInline(admin.TabularInline):
    model = Linea
    formset = LineaFormSet
    extra = 0
    min_num = 1
    validate_min = True


@admin.register(Cotizacion)
class CotizacionAdmin(admin.ModelAdmin):
    list_display = [
        "numero",
        "emisor",
        "cliente_nombre",
        "fecha_emision",
        "estado",
        "total",
        "imprimir",
    ]
    list_filter = ["estado", "emisor"]
    search_fields = ["numero", "cliente_nombre", "cliente_documento"]
    date_hierarchy = "fecha_emision"
    readonly_fields = [
        "numero",
        "estado",
        "subtotal",
        "impuesto",
        "total",
        "motivo_anulacion",
    ]
    inlines = [LineaInline]
    actions = ["marcar_enviada", "marcar_aprobada", "marcar_rechazada", "a_borrador"]

    def get_readonly_fields(self, request, obj=None):
        campos = super().get_readonly_fields(request, obj)
        # el número pertenece al emisor con el que se creó
        return [*campos, "emisor"] if obj else campos

    def has_change_permission(self, request, obj=None):
        permitido = super().has_change_permission(request, obj)
        return permitido and (obj is None or obj.editable)

    def has_delete_permission(self, request, obj=None):
        permitido = super().has_delete_permission(request, obj)
        return permitido and (obj is None or obj.editable)

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        form.instance.recalcular()

    @admin.display(description="documento")
    def imprimir(self, obj):
        try:
            url = reverse("cotizaciones:imprimir", args=[obj.pk])
        except NoReverseMatch:
            return "-"
        return format_html('<a href="{}">Ver</a>', url)

    def _cambiar(self, request, queryset, nuevo):
        cambiadas = 0
        for cotizacion in queryset:
            try:
                cambiar_estado(cotizacion, nuevo, usuario=request.user)
                cambiadas += 1
            except CotizacionError as error:
                self.message_user(request, f"{cotizacion}: {error}", messages.ERROR)
        if cambiadas:
            self.message_user(
                request, f"Cotizaciones actualizadas: {cambiadas}", messages.SUCCESS
            )

    @admin.action(description="Marcar como enviada", permissions=["change"])
    def marcar_enviada(self, request, queryset):
        self._cambiar(request, queryset, Cotizacion.Estado.ENVIADA)

    @admin.action(description="Marcar como aprobada", permissions=["change"])
    def marcar_aprobada(self, request, queryset):
        self._cambiar(request, queryset, Cotizacion.Estado.APROBADA)

    @admin.action(description="Marcar como rechazada", permissions=["change"])
    def marcar_rechazada(self, request, queryset):
        self._cambiar(request, queryset, Cotizacion.Estado.RECHAZADA)

    @admin.action(description="Volver a borrador", permissions=["change"])
    def a_borrador(self, request, queryset):
        self._cambiar(request, queryset, Cotizacion.Estado.BORRADOR)
