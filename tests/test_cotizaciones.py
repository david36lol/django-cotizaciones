import datetime
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import translation

from cotizaciones.excepciones import CotizacionError
from cotizaciones.models import Cotizacion, Emisor, Linea
from cotizaciones.numeracion import generar_numero, hoy
from cotizaciones.plantillas import INCLUIDAS
from cotizaciones.servicios import (
    TRANSICIONES,
    cambiar_estado,
    crear_cotizacion,
    reemplazar_lineas,
)
from cotizaciones.signals import estado_cambiado
from cotizaciones.templatetags.cotizaciones_formato import cantidad, importe

Estado = Cotizacion.Estado
LINEAS = [{"descripcion": "Servicio", "cantidad": 2, "precio_unitario": "50.00"}]


def crear(emisor, **datos):
    datos.setdefault("cliente_nombre", "Cliente de prueba")
    return crear_cotizacion(emisor, datos.pop("lineas", LINEAS), **datos)


class Base(TestCase):
    def setUp(self):
        self.emisor = Emisor.objects.create(nombre="Empresa A")
        self.anio = hoy().year


class NumeracionTests(Base):
    def test_correlativo_por_emisor(self):
        otro = Emisor.objects.create(nombre="Empresa B")
        self.assertEqual(crear(self.emisor).numero, f"COT-0001-{self.anio}")
        self.assertEqual(crear(self.emisor).numero, f"COT-0002-{self.anio}")
        self.assertEqual(crear(otro).numero, f"COT-0001-{self.anio}")

    def test_no_reutiliza_el_numero_de_una_borrada(self):
        crear(self.emisor).delete()
        self.assertEqual(crear(self.emisor).numero, f"COT-0002-{self.anio}")

    def test_salta_los_ya_usados_si_el_contador_retrocede(self):
        crear(self.emisor)
        Emisor.objects.update(correlativo=1)
        self.assertEqual(crear(self.emisor).numero, f"COT-0002-{self.anio}")

    def test_reinicia_cada_anio(self):
        Emisor.objects.update(correlativo=99, correlativo_anio=self.anio - 1)
        self.assertEqual(crear(self.emisor).numero, f"COT-0001-{self.anio}")

    def test_respeta_el_correlativo_inicial(self):
        Emisor.objects.update(correlativo=500)
        self.assertEqual(crear(self.emisor).numero, f"COT-0500-{self.anio}")

    def test_un_fallo_no_consume_numero(self):
        with self.assertRaises(CotizacionError):
            crear(self.emisor, lineas=[])
        self.assertEqual(crear(self.emisor).numero, f"COT-0001-{self.anio}")

    def test_la_base_impide_repetidos(self):
        numero = crear(self.emisor).numero
        with self.assertRaises(IntegrityError), transaction.atomic():
            Cotizacion.objects.create(
                emisor=self.emisor,
                numero=numero,
                cliente_nombre="x",
                tasa_impuesto=18,
            )

    def test_prefijo_valido(self):
        for prefijo in ["", "cot", "A-B", "A B", "COT\n"]:
            with self.subTest(prefijo), self.assertRaises(ValidationError):
                Emisor(nombre="x", prefijo=prefijo).full_clean()

    @override_settings(USE_TZ=False)
    def test_funciona_sin_zonas_horarias(self):
        self.assertTrue(crear(self.emisor).numero)


class NumeracionSinTransaccionTests(TransactionTestCase):
    def test_exige_transaccion(self):
        emisor = Emisor.objects.create(nombre="A")
        with self.assertRaises(transaction.TransactionManagementError):
            generar_numero(emisor)


class ImportesTests(Base):
    def test_calcula_y_guarda(self):
        c = crear(self.emisor, descuento="10")
        c.refresh_from_db()
        self.assertEqual(c.subtotal, 100)
        self.assertEqual(c.impuesto, Decimal("16.20"))
        self.assertEqual(c.total, Decimal("106.20"))

    def test_no_acepta_importes_del_cliente(self):
        for campo in ["total", "subtotal", "impuesto", "numero", "estado"]:
            with self.subTest(campo), self.assertRaises(CotizacionError):
                crear(self.emisor, **{campo: "1"})
        with self.assertRaises(CotizacionError):
            crear(self.emisor, lineas=[{**LINEAS[0], "importe": "1"}])

    def test_sin_impuesto(self):
        self.assertEqual(crear(self.emisor, aplica_impuesto=False).total, 100)

    def test_cambiar_la_tasa_no_altera_las_emitidas(self):
        c = crear(self.emisor)
        Emisor.objects.update(tasa_impuesto=10)
        c = Cotizacion.objects.get(pk=c.pk)
        self.assertEqual(c.recalcular().total, 118)

    def test_reemplazar_lineas(self):
        c = crear(self.emisor)
        reemplazar_lineas(c, [{"descripcion": "Otro", "precio_unitario": "10"}])
        c.refresh_from_db()
        self.assertEqual(
            (c.lineas.get().descripcion, c.total), ("Otro", Decimal("11.80"))
        )

    def test_si_falla_conserva_las_lineas(self):
        c = crear(self.emisor)
        malas = [
            {"descripcion": "Bien", "precio_unitario": "1"},
            {"descripcion": "Mal", "precio_unitario": "-1"},
        ]
        with self.assertRaises(ValidationError):
            reemplazar_lineas(c, malas)
        self.assertEqual(c.lineas.get().descripcion, "Servicio")

    def test_vigencia_por_defecto(self):
        c = crear(self.emisor, fecha_emision=datetime.date(2026, 1, 1))
        self.assertEqual(c.valida_hasta, datetime.date(2026, 1, 16))

    def test_enlace_opcional_al_cliente_del_proyecto(self):
        usuario = User.objects.create(username="cliente")
        c = crear(self.emisor, cliente=usuario)
        self.assertEqual(Cotizacion.objects.get(pk=c.pk).cliente, usuario)


class EstadosTests(Base):
    def test_transiciones(self):
        for desde in Estado:
            for hasta in Estado:
                with self.subTest(desde=desde, hasta=hasta):
                    c = crear(self.emisor)
                    Cotizacion.objects.filter(pk=c.pk).update(estado=desde)
                    if hasta in TRANSICIONES[desde]:
                        cambiar_estado(c, hasta, motivo="Motivo")
                        c.refresh_from_db()
                        self.assertEqual(c.estado, hasta)
                    else:
                        with self.assertRaises(CotizacionError):
                            cambiar_estado(c, hasta, motivo="Motivo")

    def test_estado_desconocido(self):
        with self.assertRaises(CotizacionError):
            cambiar_estado(crear(self.emisor), "pagada")

    def test_anular_exige_motivo(self):
        c = crear(self.emisor)
        cambiar_estado(c, Estado.APROBADA)
        for motivo in ["", "   ", "x" * 301]:
            with self.subTest(motivo[:5]), self.assertRaises(CotizacionError):
                cambiar_estado(c, Estado.ANULADA, motivo=motivo)
        cambiar_estado(c, Estado.ANULADA, motivo="El cliente desistió")
        c.refresh_from_db()
        self.assertEqual(c.motivo_anulacion, "El cliente desistió")

    def test_un_objeto_desactualizado_no_salta_las_reglas(self):
        c = crear(self.emisor)
        vieja = Cotizacion.objects.get(pk=c.pk)
        cambiar_estado(c, Estado.APROBADA)
        with self.assertRaises(CotizacionError):
            reemplazar_lineas(vieja, LINEAS)

    def test_no_se_modifica_fuera_de_borrador(self):
        c = crear(self.emisor)
        cambiar_estado(c, Estado.ENVIADA)
        with self.assertRaises(CotizacionError):
            c.recalcular()

    def test_no_se_envia_sin_lineas(self):
        c = Cotizacion.objects.create(emisor=self.emisor, cliente_nombre="x")
        with self.assertRaises(CotizacionError):
            cambiar_estado(c, Estado.ENVIADA)

    def test_senal_despues_de_confirmar(self):
        recibidas = []

        def receptor(**datos):
            recibidas.append((datos["anterior"], datos["nuevo"], datos["usuario"]))

        estado_cambiado.connect(receptor)
        self.addCleanup(estado_cambiado.disconnect, receptor)
        c = crear(self.emisor)
        with self.captureOnCommitCallbacks() as pendientes:
            cambiar_estado(c, Estado.ENVIADA, usuario="ana")
        self.assertEqual(recibidas, [])
        for llamada in pendientes:
            llamada()
        self.assertEqual(recibidas, [(Estado.BORRADOR, Estado.ENVIADA, "ana")])

    def test_vencida(self):
        c = crear(self.emisor, valida_hasta=hoy() - datetime.timedelta(days=1))
        self.assertFalse(c.vencida)
        cambiar_estado(c, Estado.ENVIADA)
        self.assertTrue(c.vencida)


class ImprimirTests(Base):
    def setUp(self):
        super().setUp()
        self.c = crear(self.emisor, cliente_nombre="<script>alert(1)</script>")
        self.url = reverse("cotizaciones:imprimir", args=[self.c.pk])
        self.usuario = User.objects.create_user("ana")

    def test_requiere_permiso(self):
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.client.force_login(self.usuario)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_muestra_el_documento_escapado(self):
        self.usuario.user_permissions.add(
            Permission.objects.get(codename="view_cotizacion")
        )
        self.client.force_login(self.usuario)
        respuesta = self.client.get(self.url)
        self.assertContains(respuesta, self.c.numero)
        self.assertContains(respuesta, "118.00")
        self.assertContains(respuesta, "&lt;script&gt;")
        self.assertNotContains(respuesta, "<script>")


class PlantillasTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(User.objects.create_superuser("admin"))
        self.c = crear(
            self.emisor,
            cliente_nombre="<b>Cliente</b>",
            notas="<script>x</script>",
            descuento="10",
        )
        self.url = reverse("cotizaciones:imprimir", args=[self.c.pk])

    def usada(self, respuesta):
        return respuesta.templates[0].name.rsplit("/")[-1].removesuffix(".html")

    def test_todas_muestran_los_datos_escapados(self):
        for clave in INCLUIDAS:
            with self.subTest(clave):
                Emisor.objects.update(plantilla=clave)
                respuesta = self.client.get(self.url)
                self.assertEqual(self.usada(respuesta), clave)
                for texto in [self.c.numero, "Borrador", "106.20", "&lt;b&gt;Cliente"]:
                    self.assertContains(respuesta, texto)
                self.assertNotContains(respuesta, "<script>")
                self.assertNotContains(respuesta, "<img")

    def test_vista_previa_no_cambia_la_del_emisor(self):
        respuesta = self.client.get(self.url, {"plantilla": "carta"})
        self.assertEqual(self.usada(respuesta), "carta")
        self.assertEqual(self.usada(self.client.get(self.url)), "clasica")

    def test_una_clave_desconocida_no_elige_archivos(self):
        for clave in ["../base", "cotizaciones/base.html", ""]:
            with self.subTest(clave):
                respuesta = self.client.get(self.url, {"plantilla": clave})
                self.assertEqual(self.usada(respuesta), "clasica")
        Emisor.objects.update(plantilla="retirada")
        self.assertEqual(self.usada(self.client.get(self.url)), "clasica")

    @override_settings(
        COTIZACIONES_PLANTILLAS={"mia": ("Mía", "cotizaciones/plantillas/carta.html")}
    )
    def test_plantilla_del_proyecto(self):
        self.emisor.plantilla = "mia"
        self.emisor.full_clean()
        self.emisor.save()
        self.assertEqual(self.usada(self.client.get(self.url)), "carta")
        call_command("makemigrations", check=True, dry_run=True, verbosity=0)

    def test_logo_y_firmante(self):
        Emisor.objects.update(
            logo="cotizaciones/logos/a.png",
            firmante_nombre="Ana Prueba",
            firmante_cargo="Gerente",
        )
        for clave in INCLUIDAS:
            with self.subTest(clave):
                respuesta = self.client.get(self.url, {"plantilla": clave})
                self.assertContains(respuesta, "cotizaciones/logos/a.png")
                if clave != "clasica":
                    self.assertContains(respuesta, "Ana Prueba")

    def test_logo_solo_admite_imagenes(self):
        for nombre in ["a.svg", "a.html", "a.exe"]:
            with self.subTest(nombre), self.assertRaises(ValidationError):
                Emisor(nombre="x", logo=nombre).full_clean()

    def test_color(self):
        for color, texto in [
            ("#000000", "#ffffff"),
            ("#1f3a5f", "#ffffff"),
            ("#ffffff", "#000000"),
            ("#ffe066", "#000000"),
        ]:
            with self.subTest(color):
                self.assertEqual(Emisor(color=color).color_texto, texto)
        malo = Emisor(nombre="x", color="red;}")
        self.assertEqual(malo.color_seguro, "#1f3a5f")
        with self.assertRaises(ValidationError):
            malo.full_clean()


class FormatoTests(TestCase):
    def test_importe_segun_el_idioma(self):
        for idioma, esperado in [("en", "1,207.50"), ("es-mx", "1,207.50")]:
            with self.subTest(idioma), translation.override(idioma):
                self.assertEqual(importe(Decimal("1207.5")), esperado)
        with translation.override("es"):
            self.assertRegex(importe(Decimal("1207.5")), r"^1\D207,50$")

    def test_cantidad_sin_ceros_de_mas(self):
        casos = [("2.00", "2"), ("3.50", "3.5"), ("100", "100"), ("0.25", "0.25")]
        for valor, esperado in casos:
            with self.subTest(valor):
                self.assertEqual(cantidad(Decimal(valor)), esperado)


class AdminTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(User.objects.create_superuser("admin"))
        self.nueva = reverse("admin:cotizaciones_cotizacion_add")
        self.lista = reverse("admin:cotizaciones_cotizacion_changelist")

    def datos(self, **otros):
        return {
            "emisor": self.emisor.pk,
            "fecha_emision": "2026-01-01",
            "cliente_nombre": "Cliente",
            "aplica_impuesto": "on",
            "descuento": "0",
            "lineas-TOTAL_FORMS": "1",
            "lineas-INITIAL_FORMS": "0",
            "lineas-MIN_NUM_FORMS": "1",
            "lineas-MAX_NUM_FORMS": "1000",
            "lineas-0-descripcion": "Servicio",
            "lineas-0-cantidad": "2",
            "lineas-0-precio_unitario": "50",
            **otros,
        }

    def test_crear_calcula_los_importes(self):
        respuesta = self.client.post(self.nueva, self.datos(total="1"))
        self.assertRedirects(respuesta, self.lista)
        self.assertEqual(Cotizacion.objects.get().total, 118)

    def test_descuento_excesivo_es_un_error_del_formulario(self):
        respuesta = self.client.post(self.nueva, self.datos(descuento="101"))
        self.assertContains(respuesta, "El descuento no puede superar el subtotal")
        self.assertFalse(Cotizacion.objects.exists())

    def test_importe_enorme_es_un_error_del_formulario(self):
        respuesta = self.client.post(
            self.nueva,
            self.datos(
                **{
                    "lineas-0-cantidad": "99999999",
                    "lineas-0-precio_unitario": "9999999999",
                }
            ),
        )
        self.assertContains(respuesta, "demasiado grande")

    def test_sin_lineas(self):
        respuesta = self.client.post(
            self.nueva,
            self.datos(**{"lineas-0-descripcion": "", "lineas-0-precio_unitario": ""}),
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertFalse(Cotizacion.objects.exists())

    def test_una_enviada_no_se_edita_ni_se_borra(self):
        c = crear(self.emisor)
        cambiar_estado(c, Estado.ENVIADA)
        url = reverse("admin:cotizaciones_cotizacion_change", args=[c.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertEqual(self.client.post(url, self.datos()).status_code, 403)
        borrar = reverse("admin:cotizaciones_cotizacion_delete", args=[c.pk])
        self.assertEqual(self.client.post(borrar, {"post": "yes"}).status_code, 403)

    def test_acciones_de_estado(self):
        c = crear(self.emisor)
        for accion, estado in [
            ("marcar_enviada", "enviada"),
            ("marcar_rechazada", "rechazada"),
            ("a_borrador", "borrador"),
            ("marcar_aprobada", "aprobada"),
            ("marcar_enviada", "aprobada"),
        ]:
            with self.subTest(accion):
                self.client.post(
                    self.lista, {"action": accion, "_selected_action": [c.pk]}
                )
                c.refresh_from_db()
                self.assertEqual(c.estado, estado)


class PaqueteTests(TestCase):
    def test_no_faltan_migraciones(self):
        call_command("makemigrations", check=True, dry_run=True, verbosity=0)

    def test_un_error_al_guardar_no_deja_numero(self):
        emisor = Emisor.objects.create(nombre="A")
        c = Cotizacion(emisor=emisor, cliente_nombre="x")
        with patch("django.db.models.Model.save", side_effect=IntegrityError):
            with self.assertRaises(IntegrityError):
                with patch("cotizaciones.models.generar_numero", return_value="N"):
                    c.save()
        self.assertEqual(c.numero, "")
        self.assertEqual(Linea.objects.count(), 0)
