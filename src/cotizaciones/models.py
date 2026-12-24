import datetime
import re
from contextlib import contextmanager
from decimal import Decimal

from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.validators import (
    FileExtensionValidator,
    MaxValueValidator,
    MinValueValidator,
    RegexValidator,
)
from django.db import models, router, transaction

from .calculo import calcular_totales, importe_linea
from .excepciones import CotizacionError
from .numeracion import generar_numero, generar_numero_orden, hoy
from .plantillas import POR_DEFECTO, opciones

COLOR = re.compile(r"^#[0-9A-Fa-f]{6}\Z")
COLOR_POR_DEFECTO = "#1f3a5f"
PREFIJO = RegexValidator(r"^[A-Z0-9]+\Z", "Usa solo mayúsculas y números.")


class Emisor(models.Model):
    """Empresa que emite cotizaciones. Cada una lleva su propia numeración."""

    nombre = models.CharField(max_length=255)
    documento = models.CharField("RUC o documento", max_length=20, blank=True)
    direccion = models.CharField("dirección", max_length=255, blank=True)
    telefono = models.CharField("teléfono", max_length=50, blank=True)
    correo = models.EmailField(blank=True)
    pie = models.TextField(
        "pie de página", blank=True, help_text="Cuentas bancarias, condiciones, etc."
    )
    plantilla = models.CharField(max_length=50, choices=opciones, default=POR_DEFECTO)
    color = models.CharField(
        max_length=7,
        default=COLOR_POR_DEFECTO,
        validators=[RegexValidator(COLOR, "Usa el formato #1f3a5f.")],
        help_text="Color de las plantillas, por ejemplo #1f3a5f.",
    )
    logo = models.FileField(
        upload_to="cotizaciones/logos/",
        blank=True,
        validators=[FileExtensionValidator(["png", "jpg", "jpeg", "webp"])],
    )
    firmante_nombre = models.CharField("firmante", max_length=150, blank=True)
    firmante_cargo = models.CharField("cargo del firmante", max_length=150, blank=True)
    prefijo = models.CharField(max_length=10, default="COT", validators=[PREFIJO])
    nombre_impuesto = models.CharField("impuesto", max_length=20, default="IGV")
    tasa_impuesto = models.DecimalField(
        "tasa (%)",
        max_digits=5,
        decimal_places=2,
        default=18,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
    )
    moneda = models.CharField(max_length=5, default="S/")
    validez_dias = models.PositiveSmallIntegerField("validez (días)", default=15)
    correlativo = models.PositiveIntegerField(
        "próximo número", default=1, validators=[MinValueValidator(1)]
    )
    correlativo_anio = models.PositiveSmallIntegerField(null=True, editable=False)
    prefijo_orden = models.CharField(
        "prefijo de órdenes", max_length=10, default="OT", validators=[PREFIJO]
    )
    correlativo_orden = models.PositiveIntegerField(
        "próxima orden", default=1, validators=[MinValueValidator(1)]
    )
    correlativo_orden_anio = models.PositiveSmallIntegerField(null=True, editable=False)

    class Meta:
        verbose_name_plural = "emisores"
        ordering = ["nombre"]

    def __str__(self):
        return self.nombre

    @property
    def color_seguro(self):
        """El color, o el de por defecto si se guardó un valor sin validar."""
        return self.color if COLOR.match(self.color) else COLOR_POR_DEFECTO

    @property
    def color_texto(self):
        """Blanco o negro: el que mejor se lee encima de ``color_seguro``."""
        canales = [int(self.color_seguro[i : i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = (
            c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in canales
        )
        # luminancia relativa de WCAG; 0.179 da el mismo contraste con ambos
        return "#000000" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.179 else "#ffffff"


@contextmanager
def _numerar(objeto, generar, using):
    """Numera y guarda en una sola transacción; si falla, el número queda libre."""
    try:
        with transaction.atomic(using=using):
            objeto.numero = generar(objeto.emisor, using=using)
            yield
    except BaseException:
        objeto.numero = ""
        raise


class Cotizacion(models.Model):
    """
    Cotización con los datos del cliente y del impuesto copiados al emitirla: si
    luego cambian, el documento ya emitido no se altera.
    """

    class Estado(models.TextChoices):
        BORRADOR = "borrador", "Borrador"
        ENVIADA = "enviada", "Enviada"
        APROBADA = "aprobada", "Aprobada"
        RECHAZADA = "rechazada", "Rechazada"
        ANULADA = "anulada", "Anulada"

    emisor = models.ForeignKey(
        Emisor, on_delete=models.PROTECT, related_name="cotizaciones"
    )
    numero = models.CharField("número", max_length=30, editable=False)
    estado = models.CharField(
        max_length=10,
        choices=Estado.choices,
        default=Estado.BORRADOR,
        db_index=True,
        editable=False,
    )
    fecha_emision = models.DateField("fecha de emisión", default=hoy)
    valida_hasta = models.DateField("válida hasta", null=True, blank=True)

    cliente_nombre = models.CharField("cliente", max_length=255)
    cliente_documento = models.CharField("RUC o DNI", max_length=20, blank=True)
    cliente_direccion = models.CharField("dirección", max_length=255, blank=True)
    cliente_contacto = models.CharField("contacto", max_length=150, blank=True)
    # Enlace opcional al modelo de clientes de cada proyecto
    cliente_tipo = models.ForeignKey(
        ContentType, on_delete=models.SET_NULL, null=True, blank=True, editable=False
    )
    cliente_pk = models.CharField(max_length=64, blank=True, editable=False)
    cliente = GenericForeignKey("cliente_tipo", "cliente_pk")

    moneda = models.CharField(max_length=5, blank=True, editable=False)
    aplica_impuesto = models.BooleanField(default=True)
    nombre_impuesto = models.CharField(max_length=20, blank=True, editable=False)
    tasa_impuesto = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, editable=False
    )
    descuento = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, validators=[MinValueValidator(0)]
    )
    subtotal = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, editable=False
    )
    impuesto = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, editable=False
    )
    total = models.DecimalField(
        max_digits=12, decimal_places=2, default=0, editable=False
    )

    tiempo_ejecucion = models.CharField(
        "tiempo de ejecución", max_length=100, blank=True
    )
    garantia = models.CharField("garantía", max_length=100, blank=True)
    forma_pago = models.CharField("forma de pago", max_length=255, blank=True)
    notas = models.TextField(blank=True)
    motivo_anulacion = models.CharField(
        "motivo de anulación", max_length=300, blank=True, editable=False
    )
    creada = models.DateTimeField(auto_now_add=True)
    modificada = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "cotización"
        verbose_name_plural = "cotizaciones"
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["emisor", "numero"], name="cotizacion_numero_por_emisor"
            )
        ]

    def __str__(self):
        return self.numero or "Cotización nueva"

    @property
    def editable(self):
        return self.estado == self.Estado.BORRADOR

    @property
    def vencida(self):
        """Enviada y fuera de plazo: ya no debería aprobarse sin revisar el precio."""
        return (
            self.estado == self.Estado.ENVIADA
            and self.valida_hasta is not None
            and self.valida_hasta < hoy()
        )

    @property
    def base(self):
        return self.subtotal - self.descuento

    def save(self, *args, **kwargs):
        if not self._state.adding or self.numero:
            return super().save(*args, **kwargs)
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        self._copiar_del_emisor()
        with _numerar(self, generar_numero, using):
            super().save(*args, **kwargs)

    def _copiar_del_emisor(self):
        self.moneda = self.moneda or self.emisor.moneda
        self.nombre_impuesto = self.nombre_impuesto or self.emisor.nombre_impuesto
        if self.tasa_impuesto is None:
            self.tasa_impuesto = self.emisor.tasa_impuesto
        if self.valida_hasta is None:
            self.valida_hasta = self.fecha_emision + datetime.timedelta(
                days=self.emisor.validez_dias
            )

    def recalcular(self):
        """Vuelve a calcular los importes a partir de las líneas guardadas."""
        if not self.editable:
            raise CotizacionError("Solo se puede modificar una cotización en borrador.")
        totales = calcular_totales(
            self.lineas.values_list("cantidad", "precio_unitario"),
            tasa=self.tasa_impuesto if self.aplica_impuesto else 0,
            descuento=self.descuento,
        )
        self.descuento = totales.descuento
        self.subtotal = totales.subtotal
        self.impuesto = totales.impuesto
        self.total = totales.total
        self.save(
            update_fields=["descuento", "subtotal", "impuesto", "total", "modificada"]
        )
        return totales


class Linea(models.Model):
    cotizacion = models.ForeignKey(
        Cotizacion, on_delete=models.CASCADE, related_name="lineas"
    )
    descripcion = models.TextField("descripción")
    cantidad = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=1,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    unidad = models.CharField(max_length=12, blank=True)
    precio_unitario = models.DecimalField(
        max_digits=12, decimal_places=2, validators=[MinValueValidator(0)]
    )

    class Meta:
        verbose_name = "línea"
        verbose_name_plural = "líneas"
        ordering = ["id"]

    def __str__(self):
        return self.descripcion[:60]

    @property
    def importe(self):
        return importe_linea(self.cantidad, self.precio_unitario)


class OrdenTrabajo(models.Model):
    """
    Trabajo a realizar a partir de una cotización aprobada.

    Copia los datos y los trabajos de la cotización, pero no los precios: así se puede
    entregar a quien lo ejecuta. Créala con ``servicios.crear_orden()``.
    """

    class Estado(models.TextChoices):
        PROGRAMADA = "programada", "Programada"
        EN_PROCESO = "en_proceso", "En proceso"
        PAUSADA = "pausada", "Pausada"
        FINALIZADA = "finalizada", "Finalizada"
        CANCELADA = "cancelada", "Cancelada"

    class Prioridad(models.TextChoices):
        BAJA = "baja", "Baja"
        NORMAL = "normal", "Normal"
        ALTA = "alta", "Alta"
        URGENTE = "urgente", "Urgente"

    EN_MARCHA = (Estado.PROGRAMADA, Estado.EN_PROCESO, Estado.PAUSADA)

    emisor = models.ForeignKey(
        Emisor, on_delete=models.PROTECT, related_name="ordenes", editable=False
    )
    cotizacion = models.ForeignKey(
        Cotizacion,
        on_delete=models.PROTECT,
        related_name="ordenes",
        editable=False,
        verbose_name="cotización",
    )
    numero = models.CharField("número", max_length=30, editable=False)
    estado = models.CharField(
        max_length=10,
        choices=Estado.choices,
        default=Estado.PROGRAMADA,
        db_index=True,
        editable=False,
    )
    prioridad = models.CharField(
        max_length=10, choices=Prioridad.choices, default=Prioridad.NORMAL
    )

    cliente_nombre = models.CharField("cliente", max_length=255, editable=False)
    cliente_documento = models.CharField(
        "RUC o DNI", max_length=20, blank=True, editable=False
    )
    direccion = models.CharField("lugar del trabajo", max_length=255, blank=True)
    contacto = models.CharField("contacto en el lugar", max_length=150, blank=True)
    responsable = models.CharField(max_length=150, blank=True)

    inicio_previsto = models.DateField("inicio previsto", null=True, blank=True)
    fin_previsto = models.DateField("fin previsto", null=True, blank=True)
    inicio_real = models.DateTimeField("inicio real", null=True, editable=False)
    fin_real = models.DateTimeField("fin real", null=True, editable=False)

    observaciones = models.TextField(blank=True)
    notas_cierre = models.TextField("notas de cierre", blank=True)
    motivo_cancelacion = models.CharField(
        "motivo de cancelación", max_length=300, blank=True, editable=False
    )
    creada = models.DateTimeField(auto_now_add=True)
    modificada = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "orden de trabajo"
        verbose_name_plural = "órdenes de trabajo"
        ordering = ["-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["emisor", "numero"], name="orden_numero_por_emisor"
            ),
            models.UniqueConstraint(
                fields=["cotizacion"],
                condition=~models.Q(estado="cancelada"),
                name="orden_vigente_por_cotizacion",
            ),
        ]

    def __str__(self):
        return self.numero or "Orden nueva"

    @property
    def editable(self):
        return self.estado in self.EN_MARCHA

    @property
    def atrasada(self):
        """Sigue en marcha después de su fecha de fin prevista."""
        return (
            self.editable
            and self.fin_previsto is not None
            and self.fin_previsto < hoy()
        )

    def clean(self):
        if (
            self.inicio_previsto
            and self.fin_previsto
            and self.fin_previsto < self.inicio_previsto
        ):
            raise ValidationError(
                {"fin_previsto": "El fin previsto no puede ser anterior al inicio."}
            )

    def save(self, *args, **kwargs):
        if not self._state.adding or self.numero:
            return super().save(*args, **kwargs)
        using = kwargs.get("using") or router.db_for_write(type(self), instance=self)
        with _numerar(self, generar_numero_orden, using):
            super().save(*args, **kwargs)


class LineaOrden(models.Model):
    orden = models.ForeignKey(
        OrdenTrabajo, on_delete=models.CASCADE, related_name="lineas"
    )
    descripcion = models.TextField("descripción")
    cantidad = models.DecimalField(max_digits=10, decimal_places=2)
    unidad = models.CharField(max_length=12, blank=True)

    class Meta:
        verbose_name = "trabajo"
        verbose_name_plural = "trabajos"
        ordering = ["id"]

    def __str__(self):
        return self.descripcion[:60]
