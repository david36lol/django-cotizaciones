from decimal import Decimal
from unittest import TestCase

from cotizaciones.calculo import calcular_totales, importe_linea
from cotizaciones.excepciones import CotizacionError


class CalculoTests(TestCase):
    def test_subtotal_impuesto_y_total(self):
        t = calcular_totales([("2", "50.00"), (1, "100")], tasa=18)
        self.assertEqual(
            (t.subtotal, t.impuesto, t.total),
            (Decimal("200.00"), Decimal("36.00"), Decimal("236.00")),
        )

    def test_el_descuento_se_aplica_antes_del_impuesto(self):
        t = calcular_totales([(1, "200")], tasa=18, descuento="50")
        self.assertEqual((t.base, t.impuesto, t.total), (150, 27, 177))

    def test_redondea_medio_centimo_hacia_arriba(self):
        self.assertEqual(importe_linea("0.5", "0.05"), Decimal("0.03"))
        self.assertEqual(
            calcular_totales([(1, "0.25")], tasa=18).impuesto, Decimal("0.05")
        )

    def test_el_total_cuadra_con_las_lineas_redondeadas(self):
        lineas = [("0.33", "0.10")] * 3
        t = calcular_totales(lineas)
        self.assertEqual(t.total, sum(importe_linea(*linea) for linea in lineas))

    def test_sin_lineas(self):
        self.assertEqual(calcular_totales([], tasa=18).total, 0)

    def test_rechaza_valores_invalidos(self):
        casos = [
            {"lineas": [(0, "1")]},
            {"lineas": [("-1", "1")]},
            {"lineas": [(1, "-1")]},
            {"lineas": [(1, 0.1)]},
            {"lineas": [(1, "abc")]},
            {"lineas": [(1, None)]},
            {"lineas": [(1, "NaN")]},
            {"lineas": [(1, "Infinity")]},
            {"lineas": [("99999999", "9999999999")]},
            {"lineas": [(1, "10")], "descuento": "10.01"},
            {"lineas": [(1, "10")], "descuento": "-1"},
            {"lineas": [(1, "10")], "tasa": 101},
            {"lineas": [(1, "10")], "tasa": -1},
        ]
        for caso in casos:
            with self.subTest(caso), self.assertRaises(CotizacionError):
                calcular_totales(**caso)
