from django.dispatch import Signal

# Se envía cuando el cambio ya está confirmado en la base de datos.
# Argumentos: cotizacion, anterior, nuevo, usuario.
estado_cambiado = Signal()

# Lo mismo para las órdenes de trabajo. Argumentos: orden, anterior, nuevo, usuario.
orden_cambiada = Signal()
