"""Peticiones simultáneas. SQLite no bloquea filas: solo se ejecutan en PostgreSQL."""

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.db import IntegrityError, connection, transaction
from django.db.models.query import QuerySet
from django.test import TransactionTestCase

from cotizaciones.excepciones import CotizacionError
from cotizaciones.models import Cotizacion, Emisor, OrdenTrabajo
from cotizaciones.numeracion import hoy
from cotizaciones.servicios import cambiar_estado, crear_cotizacion, crear_orden
from cotizaciones.signals import estado_cambiado

LINEAS = [{"descripcion": "Servicio", "precio_unitario": "50.00"}]
HILOS = 8


def crear(emisor_id):
    # cada petición carga su propio emisor, como haría una vista
    emisor = Emisor.objects.get(pk=emisor_id)
    return crear_cotizacion(emisor, LINEAS, cliente_nombre="Cliente").numero


def en_hilo(funcion, *args):
    """Ejecuta la función y cierra la conexión propia del hilo."""
    try:
        return funcion(*args)
    finally:
        connection.close()


def esperar_bloqueo(segundos=10):
    """Vuelve cuando otra conexión está esperando a que se libere un bloqueo."""
    limite = time.monotonic() + segundos
    while time.monotonic() < limite:
        with connection.cursor() as cursor:
            cursor.execute("SELECT count(*) FROM pg_locks WHERE NOT granted")
            if cursor.fetchone()[0]:
                return
        time.sleep(0.02)
    raise AssertionError("La otra petición no llegó a esperar.")


@skipUnless(connection.vendor == "postgresql", "Necesita PostgreSQL")
class ConcurrenciaTests(TransactionTestCase):
    def setUp(self):
        self.emisor = Emisor.objects.create(nombre="Empresa A")
        self.anio = hoy().year

    def numeros(self, cantidad):
        return [f"COT-{n:04d}-{self.anio}" for n in range(1, cantidad + 1)]

    def test_muchas_a_la_vez_sin_repetidos_ni_huecos(self):
        otro = Emisor.objects.create(nombre="Empresa B")
        salida = Barrier(HILOS, timeout=10)

        def peticiones(emisor_id):
            salida.wait()
            return [crear(emisor_id) for _ in range(5)]

        with ThreadPoolExecutor(HILOS) as hilos:
            futuros = [
                (emisor.pk, hilos.submit(en_hilo, peticiones, emisor.pk))
                for emisor in [self.emisor, otro] * (HILOS // 2)
            ]
            obtenidos = {self.emisor.pk: [], otro.pk: []}
            for emisor_id, futuro in futuros:
                obtenidos[emisor_id] += futuro.result(timeout=30)
        for lista in obtenidos.values():
            self.assertEqual(sorted(lista), self.numeros(5 * HILOS // 2))

    def test_la_segunda_espera_a_la_primera(self):
        with ThreadPoolExecutor(1) as hilos:
            with transaction.atomic():
                primera = crear(self.emisor.pk)
                futuro = hilos.submit(en_hilo, crear, self.emisor.pk)
                esperar_bloqueo()
            segunda = futuro.result(timeout=10)
        self.assertEqual([primera, segunda], self.numeros(2))

    def test_si_la_primera_falla_la_segunda_usa_su_numero(self):
        with ThreadPoolExecutor(1) as hilos:
            with transaction.atomic():
                crear(self.emisor.pk)
                futuro = hilos.submit(en_hilo, crear, self.emisor.pk)
                esperar_bloqueo()
                transaction.set_rollback(True)
            self.assertEqual(futuro.result(timeout=10), self.numeros(1)[0])

    def test_control_sin_bloqueo_se_repite_el_numero(self):
        """Demuestra que estas pruebas detectarían la falta del bloqueo."""
        sin_bloqueo = patch.object(
            QuerySet, "select_for_update", lambda self, **opciones: self
        )
        with sin_bloqueo, ThreadPoolExecutor(1) as hilos:
            with transaction.atomic():
                crear(self.emisor.pk)
                futuro = hilos.submit(en_hilo, crear, self.emisor.pk)
                esperar_bloqueo()
            with self.assertRaises(IntegrityError):
                futuro.result(timeout=10)

    def test_dos_aprobaciones_a_la_vez_solo_cuentan_una(self):
        crear(self.emisor.pk)
        avisos = []

        def receptor(**datos):
            avisos.append(datos["nuevo"])

        def aprobar():
            return cambiar_estado(Cotizacion.objects.get(), "aprobada")

        estado_cambiado.connect(receptor)
        self.addCleanup(estado_cambiado.disconnect, receptor)
        with ThreadPoolExecutor(1) as hilos:
            with transaction.atomic():
                aprobar()
                futuro = hilos.submit(en_hilo, aprobar)
                esperar_bloqueo()
            with self.assertRaises(CotizacionError):
                futuro.result(timeout=10)
        self.assertEqual(avisos, ["aprobada"])

    def orden(self):
        return crear_orden(Cotizacion.objects.get())

    def anular(self):
        return cambiar_estado(Cotizacion.objects.get(), "anulada", motivo="x")

    def test_orden_y_otra_operacion_a_la_vez_solo_vale_la_primera(self):
        casos = [
            (self.orden, self.orden),
            (self.orden, self.anular),
            (self.anular, self.orden),
        ]
        for primera, segunda in casos:
            with self.subTest(primera=primera.__name__, segunda=segunda.__name__):
                OrdenTrabajo.objects.all().delete()
                Cotizacion.objects.all().delete()
                crear(self.emisor.pk)
                cambiar_estado(Cotizacion.objects.get(), "aprobada")
                with ThreadPoolExecutor(1) as hilos:
                    with transaction.atomic():
                        primera()
                        futuro = hilos.submit(en_hilo, segunda)
                        esperar_bloqueo()
                    with self.assertRaises(CotizacionError):
                        futuro.result(timeout=10)
                ordenes = OrdenTrabajo.objects.count()
                self.assertEqual(ordenes, 1 if primera == self.orden else 0)

    def test_ordenes_a_la_vez_sin_numeros_repetidos(self):
        for _ in range(HILOS):
            crear(self.emisor.pk)
        for cotizacion in Cotizacion.objects.all():
            cambiar_estado(cotizacion, "aprobada")
        salida = Barrier(HILOS, timeout=10)

        def crear_una(pk):
            cotizacion = Cotizacion.objects.get(pk=pk)
            salida.wait()
            return crear_orden(cotizacion).numero

        with ThreadPoolExecutor(HILOS) as hilos:
            futuros = [
                hilos.submit(en_hilo, crear_una, pk)
                for pk in Cotizacion.objects.values_list("pk", flat=True)
            ]
            numeros = sorted(f.result(timeout=30) for f in futuros)
        esperados = [f"OT-{n:04d}-{self.anio}" for n in range(1, HILOS + 1)]
        self.assertEqual(numeros, esperados)
