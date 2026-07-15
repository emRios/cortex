"""E2E nivel 1: conversaciones completas contra el YAML real de producción.

Recorre encuestas enteras (taller_v3) turno por turno a través de
`IntentClassifierAdapter` en modo lite, replicando el comportamiento del
call site de GB (websocket_server.py:2683-2745):

- construye `extract_fields` desde `extraction.fields` igual que GB (ws:2694);
- aplica el threshold de campaña (`flow_config.intent_threshold`) igual que
  GB (ws:2728-2731) — bajo threshold el turno cae al "LLM" (aquí, un stub);
- copia `extracted` a variables de sesión con coerción a str (ws:3527).

Cero mocks del adapter: es el objeto real en modo lite, sin bundle ONNX.
"""
from __future__ import annotations

from pathlib import Path

import pytest

yaml = pytest.importorskip("yaml")

from intent_classifier_adapter import IntentClassifierAdapter, RouterResult

YAML_TALLER = Path(__file__).resolve().parents[2] / "data" / "test_admosa_taller_encuesta_v3.yaml"


class ConversationDriver:
    """Réplica mínima del consumo de RouterResult que hace GB por turno."""

    def __init__(self, campaign_yaml: Path):
        doc = yaml.safe_load(campaign_yaml.read_text(encoding="utf-8"))
        self.flow = doc["flow"]
        self.field_lookup = {f["name"]: f for f in doc["extraction"]["fields"]}
        # Normalización del threshold igual que campaign_loader.py:119-127.
        raw = (doc.get("flow_config") or {}).get("intent_threshold", 0.7)
        self.threshold = raw / 100 if raw > 1 else float(raw)
        self.state = (doc.get("flow_config") or {}).get("initial_state", "SALUDO")
        self.adapter = IntentClassifierAdapter(intent_backend="lite")
        self.variables: dict[str, str] = {}
        self.visited = [self.state]
        self.abstentions: list[tuple[str, str]] = []  # (estado, texto)

    def _state_ctx(self):
        st = self.flow[self.state]
        transitions = st.get("transitions") or {}
        efi = None
        if st.get("extract_fields"):
            # Réplica de ws:2686-2697.
            efi = []
            for fname in st["extract_fields"]:
                fc = self.field_lookup.get(fname)
                if fc:
                    info = {
                        "name": fc["name"],
                        "description": fc.get("description", ""),
                        "type": fc["type"],
                    }
                    if fc.get("choices"):
                        info["choices"] = fc["choices"]
                    efi.append(info)
        return transitions, efi

    @property
    def is_terminal(self) -> bool:
        st = self.flow[self.state]
        return bool(st.get("is_terminal")) or not (st.get("transitions") or {})

    async def turn(self, text: str) -> RouterResult:
        """Un turno del cliente. Si el lite resuelve, avanza el FSM y guarda
        variables (como GB); si se abstiene, registra la abstención y espera
        `llm_resolve` (el stub del flujo LLM)."""
        transitions, efi = self._state_ctx()
        result = await self.adapter.classify_intent(
            transcript=text,
            current_state=self.state,
            transitions=transitions,
            extract_fields=efi,
        )
        if result.confidence >= self.threshold and result.transition:
            if result.extracted:
                for k, v in result.extracted.items():
                    if v is not None:
                        self.variables[str(k)] = str(v)  # ws:3527
            self.state = result.transition
            self.visited.append(self.state)
        else:
            self.abstentions.append((self.state, text))
        return result

    def llm_resolve(self, transition_key: str) -> None:
        """Stub del fallback LLM: en producción, tras la abstención del lite,
        el LLM grande decide la transición (auditoría GB P1)."""
        transitions, _ = self._state_ctx()
        self.state = transitions[transition_key]
        self.visited.append(self.state)


@pytest.fixture
def driver() -> ConversationDriver:
    if not YAML_TALLER.exists():
        pytest.skip(f"YAML de campaña no disponible: {YAML_TALLER}")
    return ConversationDriver(YAML_TALLER)


async def test_encuesta_feliz_completa_sin_llm(driver):
    """Cliente cooperador de principio a fin: 11 turnos, CERO llamadas LLM,
    los 9 campos + comentario resueltos por el lite."""
    guion = [
        ("sí así es", "MOTIVO_LLAMADA"),
        ("sí claro", "PREGUNTA_1"),
        ("muy bueno", "P2_TRAS_P1_POSITIVO"),
        ("bueno", "P3_TRAS_P2_POSITIVO"),
        ("excelente", "P4_TRAS_P3_POSITIVO"),
        ("sí", "P5_TRAS_P4_SI"),
        ("sí me informaron", "P6_TRAS_P5_SI"),
        ("así es", "P7_TRAS_P6_SI"),
        ("muy bien", "P8_TRAS_P7_POSITIVO"),
        ("bien", "P9_TRAS_P8_POSITIVO"),
        ("sí está bien", "COMENTARIOS_FINALES"),
        ("no ninguna", "CIERRE_ENCUESTA"),
    ]
    for texto, estado_esperado in guion:
        await driver.turn(texto)
        assert driver.state == estado_esperado, (
            f"tras {texto!r} esperaba {estado_esperado}, quedó en "
            f"{driver.state} (visitados: {driver.visited})"
        )

    assert driver.is_terminal
    assert driver.abstentions == []  # cero LLM en toda la llamada
    assert driver.variables == {
        "t1_calificacion_tiempo_espera_recepcion": "Muy bueno",
        "t2_calificacion_tiempo_devolucion": "Bueno",
        "t3_calificacion_trabajo_reparacion": "Muy bueno",
        "t4_devolucion_limpia": "Si",
        "t5_informacion_trabajos_realizados": "Si",
        "t6_entrega_repuestos_reemplazados": "Si",
        "t7_calificacion_atencion_asesor": "Muy bueno",
        "t8_calificacion_orden_limpieza_instalaciones": "Bueno",
        "t9_conformidad_costo_servicio_factura": "Si",
    }


async def test_encuesta_con_quejas_ruta_p10(driver):
    """Cliente insatisfecho: respuestas negativas, no conforme con el costo,
    P10 y comentario final — todo por el lite, cero LLM."""
    comentario = "El precio del repuesto me pareció muy caro, deberían revisarlo."
    guion = [
        ("aló sí dígame", "MOTIVO_LLAMADA"),
        ("está bien", "PREGUNTA_1"),
        ("regular", "P2_TRAS_P1_NEGATIVO"),
        ("malo", "P3_TRAS_P2_NEGATIVO"),
        ("más o menos", "P4_TRAS_P3_NEGATIVO"),
        ("no", "P5_TRAS_P4_NO"),
        ("aún no ha sido entregada", "P6_TRAS_P5_NO"),
        ("eh no", "P7_TRAS_P6_NO"),
        ("regular", "P8_TRAS_P7_NEGATIVO"),
        ("muy malo", "P9_TRAS_P8_NEGATIVO"),
        ("me pareció muy caro", "PREGUNTA_10"),
        ("por la mano de obra", "COMENTARIOS_FINALES_TRAS_P10"),
        (comentario, "CIERRE_ENCUESTA"),
    ]
    for texto, estado_esperado in guion:
        await driver.turn(texto)
        assert driver.state == estado_esperado, (
            f"tras {texto!r} esperaba {estado_esperado}, quedó en "
            f"{driver.state} (visitados: {driver.visited})"
        )

    assert driver.is_terminal
    assert driver.abstentions == []
    # Calificaciones negativas y polaridades mapeadas al enum exacto del YAML.
    assert driver.variables["t1_calificacion_tiempo_espera_recepcion"] == "Regular"
    assert driver.variables["t4_devolucion_limpia"] == "No"
    assert driver.variables["t9_conformidad_costo_servicio_factura"] == "No"
    assert driver.variables["t10_inconformidad_precio_repuesto_mano_obra"] == "Mano de obra"
    # El comentario preserva el transcript ORIGINAL (acentos, puntuación).
    assert driver.variables["queja_comentario_sugerencia"] == comentario


async def test_encuesta_con_ruido_cae_a_llm_y_se_recupera(driver):
    """Buzón de voz y colapso de escala: el lite se abstiene (transition=None,
    confidence bajo threshold) y el stub LLM resuelve — la llamada continúa."""
    # Turno 1: buzón de voz transcrito → abstención → "LLM" manda a aclaración.
    r = await driver.turn("gracias por favor deje su mensaje después del tono")
    assert r.transition is None and r.confidence < driver.threshold
    assert driver.state == "SALUDO"  # el lite NO movió el FSM
    driver.llm_resolve("respuesta_ambigua")
    assert driver.state == "ACLARACION_SALUDO"

    # Turno 2: ahora sí contesta la persona → lite resuelve.
    await driver.turn("sí soy yo")
    assert driver.state == "MOTIVO_LLAMADA"

    await driver.turn("claro que sí")
    assert driver.state == "PREGUNTA_1"

    # Turno 4: colapso de escala ("sí" sin nivel) → abstención → "LLM" decide.
    r = await driver.turn("sí")
    assert r.transition is None and r.confidence < driver.threshold
    assert "t1_calificacion_tiempo_espera_recepcion" not in driver.variables
    driver.llm_resolve("respuesta_positiva")
    assert driver.state == "P2_TRAS_P1_POSITIVO"

    # La llamada siguió; hubo exactamente 2 abstenciones (las esperadas).
    assert len(driver.abstentions) == 2
