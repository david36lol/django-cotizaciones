from django.dispatch import Signal

# Se envía cuando el cambio ya está confirmado en la base de datos.
# Argumentos: cotizacion, anterior, nuevo, usuario.
estado_cambiado = Signal()
