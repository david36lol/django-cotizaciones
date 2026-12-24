import datetime
from decimal import Decimal

from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from django.test import TestCase
from django.urls import reverse

from cotizaciones.excepciones import CotizacionError
from cotizaciones.models import Emisor, OrdenTrabajo
from cotizaciones.numeracion import hoy
from cotizaciones.servicios import (
    TRANSICIONES_ORDEN,
    cambiar_estado,
    cambiar_estado_orden,
    crear_cotizacion,
    crear_orden,
)
from cotizaciones.signals import orden_cambiada

Estado = OrdenTrabajo.Estado
LINEAS = [
    {
        "descripcion": "Mantenimiento",
        "cantidad": "2.5",
        "unidad": "SRV",
        "precio_unitario": "987.65",
    },
    {"descripcion": "Repuestos", "precio_unitario": "43.21"},
]


class Base(TestCase):
    def setUp(self):
        self.emisor = Emisor.objects.create(nombre="Empresa A")
        self.anio = hoy().year

    def aprobada(self, emisor=None, **datos):
        datos = {"cliente_nombre": "Cliente", **datos}
        cotizacion = crear_cotizacion(emisor or self.emisor, LINEAS, **datos)
        return cambiar_estado(cotizacion, "aprobada")


class CrearTests(Base):
    def test_copia_los_datos_sin_precios(self):
        cotizacion = self.aprobada(
            cliente_documento="123",
            cliente_direccion="Calle 1",
            cliente_contacto="Ana",
        )
        orden = crear_orden(cotizacion, responsable="Luis", prioridad="alta")
        orden.refresh_from_db()
        self.assertEqual(orden.numero, f"OT-0001-{self.anio}")
        self.assertEqual(orden.estado, Estado.PROGRAMADA)
        self.assertEqual(
            (orden.cliente_nombre, orden.cliente_documento, orden.direccion),
            ("Cliente", "123", "Calle 1"),
        )
        self.assertEqual((orden.contacto, orden.responsable), ("Ana", "Luis"))
        self.assertEqual(
            list(orden.lineas.values_list("descripcion", "cantidad", "unidad")),
            [("Mantenimiento", Decimal("2.50"), "SRV"), ("Repuestos", 1, "")],
        )

    def test_se_puede_cambiar_el_lugar(self):
        orden = crear_orden(self.aprobada(cliente_direccion="A"), direccion="B")
        self.assertEqual(orden.direccion, "B")

    def test_solo_de_una_aprobada(self):
        cotizacion = crear_cotizacion(self.emisor, LINEAS, cliente_nombre="x")
        for estado in ["borrador", "enviada", "rechazada", "anulada"]:
            type(cotizacion).objects.update(estado=estado)
            with self.subTest(estado), self.assertRaises(CotizacionError):
                crear_orden(cotizacion)
        self.assertFalse(OrdenTrabajo.objects.exists())

    def test_una_sola_vigente_por_cotizacion(self):
        cotizacion = self.aprobada()
        orden = crear_orden(cotizacion)
        with self.assertRaisesMessage(CotizacionError, orden.numero):
            crear_orden(cotizacion)
        cambiar_estado_orden(orden, "cancelada", motivo="Cambio de fecha")
        nueva = crear_orden(cotizacion)
        self.assertEqual(nueva.numero, f"OT-0002-{self.anio}")
        cambiar_estado_orden(nueva, "en_proceso")
        cambiar_estado_orden(nueva, "finalizada")
        with self.assertRaises(CotizacionError):
            crear_orden(cotizacion)

    def test_la_base_impide_dos_vigentes(self):
        cotizacion = self.aprobada()
        crear_orden(cotizacion)
        with self.assertRaises(IntegrityError), transaction.atomic():
            OrdenTrabajo.objects.create(
                cotizacion=cotizacion, emisor=self.emisor, cliente_nombre="x"
            )

    def test_numeracion_por_emisor_e_independiente(self):
        otro = Emisor.objects.create(nombre="B", prefijo_orden="SERV")
        self.aprobada()
        crear_orden(self.aprobada())
        orden = crear_orden(self.aprobada())
        self.assertEqual(orden.numero, f"OT-0002-{self.anio}")
        self.assertEqual(
            crear_orden(self.aprobada(otro)).numero, f"SERV-0001-{self.anio}"
        )
        self.emisor.refresh_from_db()
        self.assertEqual(
            (self.emisor.correlativo, self.emisor.correlativo_orden), (4, 3)
        )

    def test_reinicia_cada_anio(self):
        Emisor.objects.update(
            correlativo_orden=99, correlativo_orden_anio=self.anio - 1
        )
        self.assertEqual(crear_orden(self.aprobada()).numero, f"OT-0001-{self.anio}")

    def test_datos_invalidos_no_consumen_numero(self):
        cotizacion = self.aprobada()
        hoy_ = hoy()
        ayer = hoy_ - datetime.timedelta(days=1)
        with self.assertRaises(ValidationError):
            crear_orden(cotizacion, inicio_previsto=hoy_, fin_previsto=ayer)
        with self.assertRaises(ValidationError):
            crear_orden(cotizacion, prioridad="altísima")
        for campo in ["numero", "estado", "total", "cliente_nombre"]:
            with self.subTest(campo), self.assertRaises(CotizacionError):
                crear_orden(cotizacion, **{campo: "x"})
        self.assertEqual(crear_orden(cotizacion).numero, f"OT-0001-{self.anio}")


class EstadosTests(Base):
    def test_transiciones(self):
        orden = crear_orden(self.aprobada())
        for desde in Estado:
            for hasta in Estado:
                with self.subTest(desde=desde, hasta=hasta):
                    OrdenTrabajo.objects.update(estado=desde)
                    if hasta in TRANSICIONES_ORDEN[desde]:
                        cambiar_estado_orden(orden, hasta, motivo="Motivo")
                        self.assertEqual(orden.estado, hasta)
                    else:
                        with self.assertRaises(CotizacionError):
                            cambiar_estado_orden(orden, hasta, motivo="Motivo")
                        orden.refresh_from_db()
                        self.assertEqual(orden.estado, desde)

    def test_estado_desconocido(self):
        with self.assertRaises(CotizacionError):
            cambiar_estado_orden(crear_orden(self.aprobada()), "cobrada")

    def test_fechas_reales_y_notas(self):
        orden = crear_orden(self.aprobada())
        cambiar_estado_orden(orden, "en_proceso")
        inicio = orden.inicio_real
        self.assertIsNotNone(inicio)
        cambiar_estado_orden(orden, "pausada")
        cambiar_estado_orden(orden, "en_proceso")
        self.assertEqual(orden.inicio_real, inicio)
        self.assertIsNone(orden.fin_real)
        cambiar_estado_orden(orden, "finalizada", notas=" Todo conforme ")
        self.assertIsNotNone(orden.fin_real)
        self.assertEqual(orden.notas_cierre, "Todo conforme")

    def test_cancelar_exige_motivo(self):
        orden = crear_orden(self.aprobada())
        for motivo in ["", "  ", "x" * 301]:
            with self.subTest(motivo[:3]), self.assertRaises(CotizacionError):
                cambiar_estado_orden(orden, "cancelada", motivo=motivo)
        cambiar_estado_orden(orden, "cancelada", motivo="Sin acceso")
        self.assertEqual(orden.motivo_cancelacion, "Sin acceso")

    def test_no_se_anula_una_cotizacion_con_orden_en_marcha(self):
        cotizacion = self.aprobada()
        orden = crear_orden(cotizacion)
        for estado in ["programada", "en_proceso", "pausada"]:
            OrdenTrabajo.objects.update(estado=estado)
            with self.subTest(estado):
                with self.assertRaisesMessage(CotizacionError, orden.numero):
                    cambiar_estado(cotizacion, "anulada", motivo="x")
        cambiar_estado_orden(orden, "cancelada", motivo="x")
        cambiar_estado(cotizacion, "anulada", motivo="x")
        with self.assertRaises(CotizacionError):
            crear_orden(cotizacion)

    def test_no_se_borra_una_cotizacion_con_orden(self):
        cotizacion = self.aprobada()
        crear_orden(cotizacion)
        with self.assertRaises(ProtectedError):
            cotizacion.delete()

    def test_senal_despues_de_confirmar(self):
        recibidas = []

        def receptor(**datos):
            recibidas.append((datos["anterior"], datos["nuevo"], datos["usuario"]))

        orden_cambiada.connect(receptor)
        self.addCleanup(orden_cambiada.disconnect, receptor)
        orden = crear_orden(self.aprobada())
        with self.captureOnCommitCallbacks() as pendientes:
            cambiar_estado_orden(orden, "en_proceso", usuario="ana")
        self.assertEqual(recibidas, [])
        for llamada in pendientes:
            llamada()
        self.assertEqual(recibidas, [(Estado.PROGRAMADA, Estado.EN_PROCESO, "ana")])

    def test_atrasada(self):
        ayer = hoy() - datetime.timedelta(days=1)
        orden = crear_orden(self.aprobada(), fin_previsto=ayer)
        self.assertTrue(orden.atrasada)
        cambiar_estado_orden(orden, "cancelada", motivo="x")
        self.assertFalse(orden.atrasada)


class ImprimirTests(Base):
    def setUp(self):
        super().setUp()
        Emisor.objects.update(pie="Cuenta bancaria 999")
        self.orden = crear_orden(
            self.aprobada(cliente_nombre="<b>Cliente</b>"),
            observaciones="<script>x</script>",
        )
        self.url = reverse("cotizaciones:imprimir_orden", args=[self.orden.pk])

    def test_requiere_su_propio_permiso(self):
        usuario = User.objects.create_user("ana")
        self.assertEqual(self.client.get(self.url).status_code, 302)
        ver_cotizaciones = Permission.objects.get(codename="view_cotizacion")
        usuario.user_permissions.add(ver_cotizaciones)
        self.client.force_login(usuario)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        usuario.user_permissions.set(
            [Permission.objects.get(codename="view_ordentrabajo")]
        )
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_no_muestra_precios_y_escapa_los_datos(self):
        self.client.force_login(User.objects.create_superuser("admin"))
        respuesta = self.client.get(self.url)
        for texto in [
            self.orden.numero,
            self.orden.cotizacion.numero,
            "2.5 SRV",
            "&lt;b&gt;Cliente",
            "Conformidad del cliente",
        ]:
            self.assertContains(respuesta, texto)
        for texto in ["987", "43.21", "S/", "IGV", "Cuenta bancaria", "<script>"]:
            self.assertNotContains(respuesta, texto)


class AdminTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(User.objects.create_superuser("admin"))
        self.cotizaciones = reverse("admin:cotizaciones_cotizacion_changelist")
        self.lista = reverse("admin:cotizaciones_ordentrabajo_changelist")

    def accion(self, url, accion, objeto, **datos):
        return self.client.post(
            url,
            {"action": accion, "_selected_action": [objeto.pk], **datos},
            follow=True,
        )

    def editar(self, orden):
        return reverse("admin:cotizaciones_ordentrabajo_change", args=[orden.pk])

    def test_crear_desde_la_cotizacion(self):
        cotizacion = self.aprobada()
        respuesta = self.accion(self.cotizaciones, "crear_ordenes", cotizacion)
        orden = OrdenTrabajo.objects.get()
        self.assertContains(respuesta, orden.numero)
        respuesta = self.accion(self.cotizaciones, "crear_ordenes", cotizacion)
        self.assertContains(respuesta, "ya tiene la orden")
        self.assertEqual(OrdenTrabajo.objects.count(), 1)

    def test_crear_exige_permiso_de_ordenes(self):
        usuario = User.objects.create_user("ana", is_staff=True)
        permisos = Permission.objects.filter(
            codename__in=["view_cotizacion", "change_cotizacion"]
        )
        usuario.user_permissions.set(permisos)
        self.client.force_login(usuario)
        self.accion(self.cotizaciones, "crear_ordenes", self.aprobada())
        self.assertFalse(OrdenTrabajo.objects.exists())

    def test_no_se_crea_ni_se_borra_a_mano(self):
        orden = crear_orden(self.aprobada())
        nueva = reverse("admin:cotizaciones_ordentrabajo_add")
        self.assertEqual(self.client.get(nueva).status_code, 403)
        borrar = reverse("admin:cotizaciones_ordentrabajo_delete", args=[orden.pk])
        self.assertEqual(self.client.post(borrar, {"post": "yes"}).status_code, 403)

    def test_editar_la_programacion(self):
        orden = crear_orden(self.aprobada())
        datos = {
            "prioridad": "urgente",
            "responsable": "Luis",
            "inicio_previsto": "2026-02-02",
            "fin_previsto": "2026-02-01",
        }
        pagina = self.client.get(self.editar(orden))
        gestion = pagina.context["inline_admin_formsets"][0].formset.management_form
        for campo in gestion:
            self.assertContains(pagina, f'name="{campo.html_name}"')
            datos[campo.html_name] = campo.value()
        respuesta = self.client.post(self.editar(orden), datos)
        self.assertContains(respuesta, "no puede ser anterior")
        datos["fin_previsto"] = "2026-02-03"
        self.assertRedirects(self.client.post(self.editar(orden), datos), self.lista)
        orden.refresh_from_db()
        self.assertEqual((orden.prioridad, orden.responsable), ("urgente", "Luis"))
        self.assertEqual(orden.lineas.count(), 2)

    def test_acciones_de_estado(self):
        orden = crear_orden(self.aprobada())
        for accion, estado in [
            ("finalizar", "programada"),
            ("iniciar", "en_proceso"),
            ("pausar", "pausada"),
            ("iniciar", "en_proceso"),
            ("finalizar", "finalizada"),
        ]:
            with self.subTest(accion):
                self.accion(self.lista, accion, orden)
                orden.refresh_from_db()
                self.assertEqual(orden.estado, estado)
        self.assertEqual(self.client.get(self.editar(orden)).status_code, 200)
        self.assertEqual(self.client.post(self.editar(orden), {}).status_code, 403)

    def test_cancelar_pide_motivo(self):
        orden = crear_orden(self.aprobada())
        self.assertContains(self.client.get(self.lista), 'name="motivo"')
        respuesta = self.accion(self.lista, "cancelar", orden)
        self.assertContains(respuesta, "Indica el motivo")
        self.accion(self.lista, "cancelar", orden, motivo="Sin acceso")
        orden.refresh_from_db()
        self.assertEqual(
            (orden.estado, orden.motivo_cancelacion), ("cancelada", "Sin acceso")
        )
