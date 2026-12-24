# django-cotizaciones

Cotizaciones (presupuestos) para proyectos Django, en español.

- **Importes calculados en el servidor** con `Decimal`: subtotal, descuento, impuesto y total.
- **Numeración por empresa**, como `COT-0001-2026`, que reinicia cada año.
- **Estados con reglas**: borrador, enviada, aprobada, rechazada y anulada.
- **Datos congelados**: cambiar la tasa de impuesto no altera las cotizaciones emitidas.
- **Admin listo para usar** y un documento A4 que se imprime o se guarda como PDF.
- **Cuatro plantillas**, tres de ellas formales, con logo, color y firmas.

> Versión inicial (0.1). Probada con SQLite y PostgreSQL en Django 5.2, 6.0 y 6.1, también
> con peticiones simultáneas en PostgreSQL. No se ha probado en MySQL ni MariaDB.

## Instalación

Desde una copia del repositorio:

```bash
pip install .
```

```python
INSTALLED_APPS = [
    # ...
    "django.contrib.contenttypes",
    "cotizaciones",
]
```

```python
# urls.py (opcional, para el documento imprimible)
path("cotizaciones/", include("cotizaciones.urls")),
```

```bash
python manage.py migrate
```

## Uso

Crea un **emisor** (tu empresa) en el admin y luego:

```python
from cotizaciones.servicios import cambiar_estado, crear_cotizacion

cotizacion = crear_cotizacion(
    emisor,
    lineas=[
        {"descripcion": "Mantenimiento de bomba", "cantidad": 2, "precio_unitario": "150.00"},
        {"descripcion": "Repuestos", "precio_unitario": "80.00"},
    ],
    cliente_nombre="Edificio Los Olivos",
    descuento="30.00",
)

cotizacion.numero  # COT-0001-2026
cotizacion.total   # 413.00

cambiar_estado(cotizacion, "aprobada", usuario=request.user)
```

Los precios van **sin impuesto** y se pasan como texto, entero o `Decimal`, no como `float`.
Usa `aplica_impuesto=False` para cotizar sin impuesto.

Si algo no está permitido se lanza `cotizaciones.excepciones.CotizacionError`, con un mensaje
que puedes mostrar. Los datos mal formados lanzan `ValidationError` de Django.

### Estados

| Desde | Puede pasar a |
|---|---|
| Borrador | Enviada, Aprobada |
| Enviada | Borrador, Aprobada, Rechazada |
| Rechazada | Borrador |
| Aprobada | Anulada (con `motivo`) |
| Anulada | (final) |

Solo se edita en borrador. Usa siempre `cambiar_estado()` y `reemplazar_lineas()`: si asignas
los campos a mano, te saltas las reglas.

### Conectar con tu proyecto

Para enlazar tu propio modelo de clientes, pasa `cliente=mi_cliente` a `crear_cotizacion()`.
Es opcional y no sustituye a `cliente_nombre`, que se guarda como texto en el documento.

Para reaccionar a un cambio, por ejemplo creando una orden de trabajo al aprobar:

```python
from django.dispatch import receiver
from cotizaciones.signals import estado_cambiado

@receiver(estado_cambiado)
def al_aprobar(cotizacion, nuevo, **kwargs):
    if nuevo == "aprobada":
        ...
```

### Varias empresas

El paquete **no filtra por usuario**: quien tiene el permiso `view_cotizacion` ve las
cotizaciones de todos los emisores. En un sistema multiempresa, filtra en tus vistas:

```python
from cotizaciones.views import ImprimirCotizacion

class Imprimir(ImprimirCotizacion):
    def get_queryset(self):
        return super().get_queryset().filter(emisor=self.request.empresa.emisor)
```

### Plantillas

Cada emisor elige en el admin cómo se ve su documento:

| Clave | Estilo |
|---|---|
| `clasica` | Sencilla, sin firmas (por defecto) |
| `corporativa` | Recuadro con el número, tabla con color e ítems numerados |
| `carta` | Carta formal con saludo, referencia y despedida |
| `ejecutiva` | Banda de color y resumen con fechas y total |

Las tres últimas usan el **color** del emisor e incluyen espacio para la firma de la empresa y
la aceptación del cliente. El **logo** (PNG, JPG o WebP) sale en todas; para subirlo configura
`MEDIA_ROOT` y `MEDIA_URL` en tu proyecto.

Para ver una cotización con otro diseño sin guardar nada, añade `?plantilla=carta` a su URL.

La plantilla, el logo, el color, el firmante y los datos de contacto se leen del emisor al
abrir el documento: si los cambias, también cambian en las cotizaciones anteriores.

Para añadir un diseño propio:

```python
COTIZACIONES_PLANTILLAS = {
    "mia": ("Mi diseño", "mi_app/cotizacion.html"),
}
```

Puede extender `cotizaciones/base.html` y rellenar los bloques `estilos` y `contenido`.

### Formato de los números

Los importes siguen el idioma del proyecto. Con `LANGUAGE_CODE = "es"` o `"es-pe"`, Django
escribe `1 207,50`. Para obtener `1,207.50`, habitual en Perú, usa `LANGUAGE_CODE = "es-mx"`
o define tus propios formatos con `FORMAT_MODULE_PATH`.

## Qué no hace

No emite facturas electrónicas, no registra pagos y no envía correos.

## Desarrollo

```bash
pip install -e .
python -m django test tests --settings=tests.settings --pythonpath=.
```

Las pruebas de concurrencia se omiten en SQLite. Para ejecutarlas, instala `psycopg[binary]` y
define `TEST_DB=postgresql`, `PGHOST` y `PGPASSWORD`.

## Licencia

MIT
