# Cambios

## 0.2.0 (sin publicar)

- Órdenes de trabajo a partir de una cotización aprobada: numeración propia, estados,
  fechas reales, admin y documento imprimible sin precios.
- Una cotización con una orden en marcha ya no se puede anular.
- Señal `orden_cambiada`.

Al actualizar, ejecuta `python manage.py migrate`.

## 0.1.0 (2026-12-24)

- Primera versión: emisores, cotizaciones, líneas, numeración anual, impuestos,
  descuentos, estados, admin y documento imprimible.
- Plantillas clásica, corporativa, carta formal y ejecutiva, con logo, color y firmas.
