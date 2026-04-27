# Decision Engine — Casos de Uso Específicos por Campaña

## COBRANZA: Promesa Rota (BAM Mora 30)

### Escenario 1: Escalación automática por historial de incumplimientos

**Contexto:** Cliente prometió pagar Q.1,500 el 10/04/2024. No pagó. Esta es su 3ra promesa rota en 45 días.

**Con LLM solo:**
```
[Llamada de seguimiento]
LLM: "Buen día, señor López. Le recuerdo que tenía compromiso de pago
      para el 10 de abril. ¿Pudo realizarlo?"

Cliente: "Disculpe, se me olvidó. Lo hago mañana sin falta."

LLM: "Perfecto, ¿a qué hora mañana?"

Cliente: "Por la mañana."

LLM: "Excelente, queda confirmado para mañana en la mañana."

❌ No sabe que esta es la 3ra vez que dice "mañana"
❌ No sabe que las 2 promesas anteriores también fueron "se me olvidó"
❌ Acepta promesa vaga cuando ya NO debería
❌ No escala a supervisor cuando el patrón indica mala fe
❌ No ajusta el tono (debería ser más firme en 3ra promesa rota)
```

**Con Decision Engine:**
```python
ctx = SessionContext(
    customer_id="C78456",
    campaign_id="bam_mora30_promesa_rota",
    days_past_due=28,
    outstanding_balance=Decimal("1500"),
    segment="C",
    
    # Historial crítico de promesas
    historial_promesas=[
        {
            "fecha_promesa": "2024-03-15",
            "monto_prometido": 1500,
            "fecha_incumplimiento": "2024-03-16",
            "excusa": "se_me_olvido",
            "cumplida": False
        },
        {
            "fecha_promesa": "2024-03-22",
            "monto_prometido": 1500,
            "fecha_incumplimiento": "2024-03-23",
            "excusa": "no_me_alcanzo",
            "cumplida": False
        },
        {
            "fecha_promesa": "2024-04-10",
            "monto_prometido": 1500,
            "fecha_incumplimiento": "2024-04-11",  # HOY
            "excusa": None,  # Aún no se contactó
            "cumplida": False
        }
    ],
    
    promesas_rotas_consecutivas=3,
    patron_excusa="se_me_olvido",  # Siempre la misma excusa
    intent="pide_tiempo",
    state="ESCUCHA_CLIENTE"
)

# Engine evalúa reglas de escalación por promesas rotas:
reglas_promesas_rotas = [
    {
        "promesas_rotas": "== 1",
        "accion": "dar_nueva_oportunidad",
        "tono": "empatico",
        "exigir_pago": "manana_con_hora",
        "descuento_primera_rota": True
    },
    {
        "promesas_rotas": "== 2",
        "accion": "ser_mas_firme",
        "tono": "firme_pero_profesional",
        "exigir_pago": "hoy_o_manana_maximo",
        "advertir_consecuencias": True
    },
    {
        "promesas_rotas": ">= 3",
        "accion": "ESCALAR_SUPERVISOR",
        "tono": "muy_firme",
        "exigir_pago": "solo_hoy",
        "patron_malo_fe": True,
        "escalar_si_nueva_promesa_vaga": True
    }
]

# Cliente tiene 3 promesas rotas → trigger escalación
if ctx.promesas_rotas_consecutivas >= 3:
    # Detectar si es patrón de mala fe
    excusas_repetidas = [p["excusa"] for p in ctx.historial_promesas]
    patron_mala_fe = (
        len(set(excusas_repetidas)) == 1  # Siempre la misma excusa
        or all(e in ["se_me_olvido", "manana"] for e in excusas_repetidas)
    )
    
    # Si vuelve a dar fecha vaga → escalar inmediatamente
    if ctx.intent == "pide_tiempo" and patron_mala_fe:
        result = DecisionResult(
            action="escalar_supervisor",
            next_state="CIERRE_ESCALADO",
            escalation={
                "target": "SUPERVISOR_COBRANZA",
                "priority": "HIGH",
                "reason": "3_promesas_rotas_patron_mala_fe",
                "context": {
                    "promesas_incumplidas": 3,
                    "patron_excusa": "se_me_olvido_repetitivo",
                    "dias_mora": 28,
                    "monto": 1500,
                    "riesgo_default": "ALTO"
                }
            },
            script_override=(
                f"Señor {ctx.client_name}, entiendo su situación. Sin embargo, "
                f"veo que esta es la tercera vez que coordinamos un pago y no se "
                f"ha podido concretar. Las fechas anteriores fueron 15 de marzo, "
                f"22 de marzo, y 10 de abril.\n\n"
                f"Por esta razón, voy a transferirlo con un especialista que podrá "
                f"ofrecerle opciones más adecuadas a su situación. Un momento por favor."
            ),
            variables={
                "escalado": True,
                "motivo_escalacion": "3_promesas_rotas",
                "supervisor_asignado": "SUPERVISOR_001"
            },
            events=[{
                "event_type": "ESCALATION_BAD_FAITH",
                "priority": "high",
                "broken_promises": 3,
                "days_overdue": 28
            }],
            needs_llm=False,
            path="escalation"
        )

# Alternativa: Si es 2da promesa rota pero acepta pagar HOY
elif ctx.promesas_rotas_consecutivas == 2 and ctx.intent == "acepta_pagar":
    # Ser firme pero dar última oportunidad SOLO si paga HOY
    result = DecisionResult(
        action="ultima_oportunidad_hoy_obligatorio",
        next_state="ASEGURAR_FECHA_HORA",
        strategy_prompt=(
            f"Cliente tiene 2 promesas rotas previas (15-mar y 22-mar). "
            f"Dice que acepta pagar. CRÍTICO: SOLO acepta si es HOY.\n\n"
            f"Usa tono firme pero profesional:\n"
            f"'Señor {ctx.client_name}, aprecio que quiera regularizar. "
            f"Para poder proceder, el pago debe ser HOY antes de las 6:00 PM. "
            f"¿Puede confirmarlo para hoy?'\n\n"
            f"Si dice 'mañana' o fecha futura → responde:\n"
            f"'Entiendo, pero por las situaciones previas necesito que sea hoy. "
            f"Si no es posible hoy, voy a tener que transferirlo con un supervisor "
            f"que pueda evaluar otras opciones. ¿Podemos contar con el pago hoy?'\n\n"
            f"Si insiste en mañana → llama a escalation con motivo '2_promesas_rotas_tercera_vaga'."
        ),
        variables={
            "pago_obligatorio_hoy": True,
            "ultima_oportunidad": True,
            "hora_limite": "18:00"
        },
        needs_llm=True,
        path="llm_fallback"
    )
```

**Valor:**
- ✅ Detecta patrón de mala fe (3 veces misma excusa)
- ✅ Escala automáticamente a supervisor (no sigue negociando)
- ✅ Ajusta tono según número de promesas rotas (más firme cada vez)
- ✅ En 2da promesa: exige pago HOY, no acepta mañana
- ✅ Menciona fechas específicas de promesas anteriores (accountability)
- ✅ Eventos para tracking de efectividad de cobranza

---

### Escenario 2: Validación de "ya pagué" con comprobante obligatorio

**Cliente dice:** "Ya hice el pago ayer"

**Con LLM solo:**
```
LLM: "Qué bueno que pudo realizarlo. ¿Me puede dar el número de comprobante?"

Cliente: "No lo tengo a la mano, pero sí pagué."

LLM: "No se preocupe, lo verificaremos en el sistema. Muchas gracias."

❌ No validó si realmente pagó (muchos mienten)
❌ Cierra la llamada sin comprobante
❌ No sabe que cliente tiene historial de decir "ya pagué" sin haber pagado
❌ No ofrece alternativas si no tiene comprobante
```

**Con Decision Engine:**
```python
ctx = SessionContext(
    customer_id="C89321",
    campaign_id="bam_mora30_promesa_rota",
    days_past_due=25,
    outstanding_balance=Decimal("2200"),
    
    # Historial de "ya pagué" falsos
    historial_ya_pago_sin_comprobante=[
        {"fecha_llamada": "2024-03-20", "verificado": False, "pago_real": False},
        {"fecha_llamada": "2024-04-05", "verificado": False, "pago_real": False}
    ],
    
    intent="ya_pago",
    state="PRESENTACION"
)

# Engine valida historial de "ya pagué" sin comprobante
veces_dijo_ya_pago = len(ctx.historial_ya_pago_sin_comprobante)

if veces_dijo_ya_pago >= 2:
    # Cliente tiene historial de mentir sobre pagos
    result = DecisionResult(
        action="exigir_comprobante_obligatorio",
        next_state="REQUERIR_COMPROBANTE",
        strategy_prompt=(
            f"Cliente dice 'ya pagué' pero tiene historial de 2 veces anteriores "
            f"donde dijo lo mismo y no había pago real.\n\n"
            f"CRÍTICO: NO cierres la llamada sin comprobante.\n\n"
            f"Usa tono firme pero profesional:\n"
            f"'Me alegra escuchar eso, señor {ctx.client_name}. Para poder "
            f"dar seguimiento, NECESITO que me proporcione el número de "
            f"comprobante o recibo de su pago. ¿Lo tiene a la mano?'\n\n"
            f"Si dice 'no lo tengo':\n"
            f"'Entiendo. ¿En qué banco o medio realizó el pago? Puedo esperar "
            f"mientras lo busca en su correo o en la app de su banco.'\n\n"
            f"Si dice 'lo tengo en casa / no sé dónde está':\n"
            f"'Sin problema. Lo que voy a hacer es dejarle anotado que "
            f"mencionó haber pagado. Le voy a llamar mañana para que me "
            f"comparta el comprobante. Mientras tanto, si el pago no aparece "
            f"en nuestro sistema en las próximas horas, le estaré contactando "
            f"nuevamente. ¿Le parece bien?'\n\n"
            f"Si después de 2 minutos no da comprobante:\n"
            f"'Señor {ctx.client_name}, sin el comprobante no puedo verificar "
            f"el pago. Si el pago no se refleja en sistema, el saldo sigue "
            f"pendiente. ¿Está seguro de haber realizado el pago?'"
        ),
        variables={
            "comprobante_obligatorio": True,
            "historial_ya_pago_falso": veces_dijo_ya_pago,
            "seguimiento_24h": True
        },
        events=[{
            "event_type": "CLAIMED_PAYMENT_NO_PROOF",
            "priority": "medium",
            "previous_false_claims": veces_dijo_ya_pago
        }],
        needs_llm=True,
        path="llm_fallback"
    )

elif veces_dijo_ya_pago == 1:
    # Primera vez que miente, ser más suave pero firme
    result = DecisionResult(
        action="solicitar_comprobante_firme",
        next_state="REQUERIR_COMPROBANTE",
        script_override=(
            f"Me alegra que pudo realizarlo. Para poder actualizarlo en "
            f"nuestro sistema, ¿me puede proporcionar el número de comprobante "
            f"o recibo de su pago? Así doy seguimiento inmediato."
        ),
        variables={
            "comprobante_requerido": True,
            "seguimiento_verificacion": True
        },
        needs_llm=False,
        path="fast_path"
    )

else:
    # Primera vez que dice "ya pagué", confiar pero validar
    result = DecisionResult(
        action="solicitar_comprobante_normal",
        next_state="REQUERIR_COMPROBANTE",
        script_override=(
            f"Excelente, me alegra mucho. ¿Me puede compartir el número de "
            f"comprobante para verificarlo en el sistema?"
        ),
        needs_llm=False,
        path="fast_path"
    )
```

**Valor:**
- ✅ Detecta historial de "ya pagué" falsos
- ✅ Ajusta firmeza según historial (más insistente si ya mintió antes)
- ✅ NO cierra sin comprobante si hay historial sospechoso
- ✅ Ofrece esperar mientras busca el comprobante (no acepta excusas fáciles)
- ✅ Programa seguimiento a 24h si no da comprobante
- ✅ Eventos para analytics de pagos no verificados

---

## VENTA: Tarjetas Ficohsa

### Escenario 3: Recomendación inteligente por perfil + validación crediticia

**Cliente:** "Me interesa una tarjeta"

**Con LLM solo:**
```
LLM: "¡Excelente! Tenemos 5 tipos de tarjeta. ¿Dónde gasta más?
      ¿Restaurantes, supermercados, gasolina o viajes?"

Cliente: "Principalmente en restaurantes y gasolina."

LLM: "Perfecto, le recomiendo la CashBack que da 7% en restaurantes
      y la CashBack Gasolina con 7% en gasolineras. ¿Cuál prefiere?"

Cliente: "La de restaurantes suena bien."

LLM: "Genial, procedemos con la CashBack. ¿Cuál es su ingreso mensual?"

Cliente: "Como Q.4,000"

LLM: "Perfecto, con eso califica para la tarjeta."

❌ No validó si Q.4,000 califica (mínimo podría ser Q.5,000 para CashBack)
❌ No preguntó si ya tiene tarjetas (afecta aprobación)
❌ No consideró que restaurantes + gasolina = 2 tarjetas o una mixta
❌ No validó score crediticio antes de prometer aprobación
❌ Promete categoría (Clásica/Oro) sin análisis de crédito
```

**Con Decision Engine:**
```python
ctx = SessionContext(
    customer_id="PROSPECT-45123",
    campaign_id="ficohsa_venta_tarjetas",
    intent="interes_tarjeta",
    state="SONDEO",
    
    # Datos recopilados en sondeo
    datos_recopilados={
        "spending_habits": "restaurantes_gasolina",
        "ingreso_mensual": 4000,
        "tiene_otras_tarjetas": "si",
        "cantidad_tarjetas_actuales": 2,
        "uso_tarjeta_actual": "frecuente",
        "saldo_promedio_mensual": 1500
    }
)

# Engine carga matriz de elegibilidad por tarjeta
matriz_elegibilidad = {
    "CashBack": {
        "ingreso_min": 5000,  # Q.5,000 mínimo
        "score_min": 650,
        "max_tarjetas_existentes": 3,
        "categoria_por_ingreso": {
            "5000-10000": "Clasica",
            "10000-20000": "Oro",
            "20000+": "Platinum"
        }
    },
    "CashBack_Gasolina": {
        "ingreso_min": 5000,
        "score_min": 650,
        "max_tarjetas_existentes": 3
    },
    "La_Torre": {
        "ingreso_min": 4000,  # Más accesible
        "score_min": 620,
        "max_tarjetas_existentes": 4
    },
    "Disfruta_Plus": {
        "ingreso_min": 5000,
        "score_min": 650,
        "max_tarjetas_existentes": 3
    },
    "AAdvantage_Black": {
        "ingreso_min": 15000,  # Solo clientes premium
        "score_min": 720,
        "max_tarjetas_existentes": 2,
        "categoria": "Black"
    }
}

# Validar elegibilidad ANTES de recomendar
ingreso = ctx.datos_recopilados["ingreso_mensual"]
tarjetas_existentes = ctx.datos_recopilados["cantidad_tarjetas_actuales"]

# Cliente tiene Q.4,000 → NO califica para CashBack (mín Q.5,000)
# Pero SÍ califica para La Torre (mín Q.4,000)

tarjetas_elegibles = []
for tarjeta, requisitos in matriz_elegibilidad.items():
    if (
        ingreso >= requisitos["ingreso_min"]
        and tarjetas_existentes <= requisitos["max_tarjetas_existentes"]
    ):
        tarjetas_elegibles.append(tarjeta)

# tarjetas_elegibles = ["La_Torre"] únicamente

if "La_Torre" in tarjetas_elegibles and "CashBack" not in tarjetas_elegibles:
    # Cliente NO califica para CashBack pero sí para La Torre
    # Ajustar recomendación sin decepcionar
    
    result = DecisionResult(
        action="recomendar_tarjeta_elegible",
        next_state="RECOMENDAR_TARJETA",
        strategy_prompt=(
            f"Cliente gasta en restaurantes + gasolina, ingreso Q.4,000.\n\n"
            f"CRÍTICO: Con Q.4,000 NO califica para CashBack (requiere Q.5,000 mín). "
            f"SÍ califica para La Torre (requiere Q.4,000 mín).\n\n"
            f"NO menciones que no califica para CashBack (negativo). "
            f"En su lugar, presenta La Torre como MEJOR OPCIÓN:\n\n"
            f"'Fíjese que por su perfil de ingresos, la tarjeta ideal para usted "
            f"es La Torre. Le da un 10% de descuento en Supermercado La Torre, "
            f"La Torre Express y Econosuper. Primer año de membresía completamente gratis.\n\n"
            f"Además, también acumula puntos en todos los demás comercios, incluyendo "
            f"restaurantes y gasolineras donde usted gasta.\n\n"
            f"Es una tarjeta muy completa y con su ingreso actual califica sin problema. "
            f"¿Le gustaría que procedamos con La Torre?'\n\n"
            f"NO prometas categoría específica (Clásica/Oro). Di: 'La categoría la "
            f"determina análisis de crédito según su récord, pero con su perfil "
            f"tiene muy buenas posibilidades.'"
        ),
        variables={
            "tarjeta_recomendada": "La_Torre",
            "tarjetas_elegibles": ["La_Torre"],
            "razon_no_cashback": "ingreso_insuficiente",  # Para analytics, no mencionar a cliente
            "categoria_estimada": "Clasica",  # Q.4,000 → Clásica
            "probabilidad_aprobacion": "alta"
        },
        needs_llm=True,
        path="llm_fallback"
    )

elif len(tarjetas_elegibles) >= 2:
    # Cliente califica para múltiples tarjetas
    # Recomendar según hábitos de gasto
    
    spending = ctx.datos_recopilados["spending_habits"]
    
    if "restaurantes" in spending and "gasolina" in spending:
        # Ambos usos → ofrecer combo o la que más beneficio da
        
        result = DecisionResult(
            action="ofrecer_combo_tarjetas",
            next_state="RECOMENDAR_TARJETA",
            strategy_prompt=(
                f"Cliente gasta en RESTAURANTES + GASOLINA y califica para ambas.\n\n"
                f"OPCIÓN A (más beneficio): Solicitar 2 tarjetas:\n"
                f"- CashBack (7% restaurantes)\n"
                f"- CashBack Gasolina (7% gasolineras)\n"
                f"Beneficio: 7% en AMBOS rubros donde más gasta\n\n"
                f"OPCIÓN B (más simple): Solo CashBack:\n"
                f"- 7% restaurantes\n"
                f"- 3% en gasolineras (menos que opción A)\n"
                f"Beneficio: Una sola tarjeta, administración más fácil\n\n"
                f"PRESENTA OPCIÓN A PRIMERO (mayor beneficio para cliente y para banco):\n"
                f"'Fíjese que como usted gasta en restaurantes Y gasolineras, "
                f"le conviene tener las dos tarjetas especializadas: CashBack para "
                f"restaurantes con 7%, y CashBack Gasolina también con 7%. "
                f"Así maximiza sus beneficios en ambos rubros.\n\n"
                f"Ambas tienen primer año gratis y puede manejarlas desde la misma app. "
                f"¿Le gustaría aprovechar las dos, o prefiere empezar con una?'\n\n"
                f"Si cliente dice 'solo una' → recomienda CashBack (más versátil)."
            ),
            variables={
                "tarjeta_principal_recomendada": "CashBack",
                "tarjeta_secundaria_recomendada": "CashBack_Gasolina",
                "estrategia": "combo_doble_beneficio",
                "beneficio_estimado_mensual": spending_habits * 0.07  # 7% del gasto promedio
            },
            needs_llm=True,
            path="llm_fallback"
        )

elif len(tarjetas_elegibles) == 0:
    # Cliente NO califica para NINGUNA tarjeta
    # Manejar con tacto sin rechazar directamente
    
    razon_no_califica = []
    if ingreso < min(r["ingreso_min"] for r in matriz_elegibilidad.values()):
        razon_no_califica.append("ingreso_bajo")
    if tarjetas_existentes > max(r["max_tarjetas_existentes"] for r in matriz_elegibilidad.values()):
        razon_no_califica.append("muchas_tarjetas")
    
    result = DecisionResult(
        action="no_califica_aun",
        next_state="DESPEDIDA_NO_CALIFICA",
        strategy_prompt=(
            f"Cliente NO califica por: {', '.join(razon_no_califica)}.\n\n"
            f"NO digas directamente 'no califica'. Usa enfoque suave:\n\n"
            f"'Perfecto, {ctx.client_name}. Lo que voy a hacer es dejar anotado "
            f"su interés para que el área de análisis de crédito pueda evaluar "
            f"su solicitud con todos los detalles.\n\n"
            f"Ellos se comunicarán con usted en los próximos días para confirmar "
            f"si en este momento procede la tarjeta, o qué pasos seguir para "
            f"que pueda calificar próximamente.\n\n"
            f"¿Le parece bien que dejemos su solicitud anotada?'\n\n"
            f"Si pregunta 'por qué tengo que esperar' → explica con tacto:\n"
            f"'Es parte del proceso de análisis que hace el banco para asegurar "
            f"que la tarjeta sea conveniente tanto para usted como para nosotros. "
            f"Prefieren revisarlo con calma antes de dar una respuesta definitiva.'"
        ),
        variables={
            "califica": False,
            "razon_no_califica": razon_no_califica,
            "accion_sugerida": "mejorar_score_o_reducir_deuda",
            "seguimiento_30_dias": True
        },
        events=[{
            "event_type": "LEAD_NOT_QUALIFIED",
            "reasons": razon_no_califica,
            "income": ingreso,
            "existing_cards": tarjetas_existentes
        }],
        needs_llm=True,
        path="llm_fallback"
    )
```

**Valor:**
- ✅ Valida elegibilidad por ingreso ANTES de recomendar
- ✅ Ajusta recomendación según reglas de negocio (no promete lo que no puede dar)
- ✅ Detecta cuando cliente califica para múltiples tarjetas (combo strategy)
- ✅ Maneja rechazo con tacto (no dice "no califica", ofrece análisis)
- ✅ Estima categoría (Clásica/Oro) según ingreso pero NO promete
- ✅ Calcula beneficio estimado mensual para cerrar venta

---

## VENTA: Créditos Personales

### Escenario 4: Monto de crédito, plazo y tasa según score crediticio

**Cliente:** "Necesito un préstamo de Q.50,000"

**Con LLM solo:**
```
LLM: "Claro, podemos ayudarle con un préstamo de Q.50,000.
      Nuestra tasa es del 15% anual. ¿Le interesa?"

❌ No validó si Q.50,000 está dentro del rango que el cliente puede solicitar
❌ Dio tasa genérica 15% sin considerar score (podría ser 12% o 24%)
❌ No preguntó plazo deseado (afecta cuota mensual)
❌ No validó capacidad de pago (ingreso vs cuota)
❌ No consideró que cliente podría tener otro crédito activo
```

**Con Decision Engine:**
```python
ctx = SessionContext(
    customer_id="PROSPECT-78542",
    campaign_id="creditos_personales",
    intent="solicita_credito",
    state="SONDEO_NECESIDAD",
    
    # Datos recopilados
    monto_solicitado=50000,
    plazo_deseado_meses=36,  # 3 años
    ingreso_mensual=8500,
    gastos_mensuales_declarados=4000,
    creditos_actuales=[
        {"tipo": "auto", "saldo": 85000, "cuota_mensual": 2800, "meses_restantes": 48}
    ],
    
    # Score crediticio (obtenido de buró)
    score_crediticio=680,
    historial_mora_12_meses=0,
    antiguedad_sistema_financiero_meses=48
)

# Engine carga matriz de crédito por score
matriz_credito_por_score = {
    "score_800_plus": {
        "rango": (800, 850),
        "tasa_anual": 0.12,  # 12% - Mejor tasa
        "monto_max_ingreso_multiplicador": 8.0,  # Hasta 8x ingreso mensual
        "plazo_max_meses": 60,
        "relacion_deuda_ingreso_max": 0.40  # Máximo 40% de ingreso en deudas
    },
    "score_720_799": {
        "rango": (720, 799),
        "tasa_anual": 0.15,  # 15%
        "monto_max_ingreso_multiplicador": 6.0,
        "plazo_max_meses": 48,
        "relacion_deuda_ingreso_max": 0.40
    },
    "score_650_719": {
        "rango": (650, 719),
        "tasa_anual": 0.18,  # 18%
        "monto_max_ingreso_multiplicador": 5.0,
        "plazo_max_meses": 36,
        "relacion_deuda_ingreso_max": 0.35
    },
    "score_600_649": {
        "rango": (600, 649),
        "tasa_anual": 0.22,  # 22% - Mayor riesgo
        "monto_max_ingreso_multiplicador": 4.0,
        "plazo_max_meses": 24,
        "relacion_deuda_ingreso_max": 0.30
    },
    "score_below_600": {
        "rango": (0, 599),
        "aprobacion": "RECHAZAR",
        "razon": "score_insuficiente"
    }
}

# Determinar categoría del cliente
score = ctx.score_crediticio  # 680
if 650 <= score <= 719:
    perfil = matriz_credito_por_score["score_650_719"]
    # tasa_anual = 18%
    # monto_max = 5.0 * 8,500 = Q.42,500
    # plazo_max = 36 meses
    # deuda_ingreso_max = 35%

# Cliente pidió Q.50,000 pero solo puede Q.42,500
monto_max_aprobable = perfil["monto_max_ingreso_multiplicador"] * ctx.ingreso_mensual  # 42,500
monto_solicitado = ctx.monto_solicitado  # 50,000

# Validar capacidad de pago
cuota_actual_deudas = sum(c["cuota_mensual"] for c in ctx.creditos_actuales)  # Q.2,800
ingreso_disponible = ctx.ingreso_mensual - ctx.gastos_mensuales_declarados  # 8,500 - 4,000 = 4,500

# Calcular cuota del nuevo crédito
tasa_mensual = perfil["tasa_anual"] / 12  # 0.18 / 12 = 0.015
plazo = ctx.plazo_deseado_meses  # 36 meses

# Fórmula de cuota: P * [r(1+r)^n] / [(1+r)^n - 1]
if monto_solicitado <= monto_max_aprobable:
    # Calcular con monto solicitado
    cuota_nueva = calcular_cuota(monto_solicitado, tasa_mensual, plazo)
    # Q.50,000 @ 18% / 36 meses = Q.1,811/mes
else:
    # Calcular con monto máximo aprobable
    cuota_nueva = calcular_cuota(monto_max_aprobable, tasa_mensual, plazo)
    # Q.42,500 @ 18% / 36 meses = Q.1,539/mes

# Validar relación deuda/ingreso
deuda_total_proyectada = cuota_actual_deudas + cuota_nueva  # 2,800 + 1,539 = 4,339
relacion_deuda_ingreso = deuda_total_proyectada / ctx.ingreso_mensual  # 4,339 / 8,500 = 51%

if relacion_deuda_ingreso > perfil["relacion_deuda_ingreso_max"]:  # 51% > 35%
    # Cliente NO puede por capacidad de pago
    # Calcular monto máximo que SÍ puede pagar
    
    cuota_max_disponible = (ctx.ingreso_mensual * perfil["relacion_deuda_ingreso_max"]) - cuota_actual_deudas
    # (8,500 * 0.35) - 2,800 = 2,975 - 2,800 = 175
    
    # Calcular monto de crédito que genera esa cuota
    monto_aprobable_por_capacidad = calcular_monto_desde_cuota(cuota_max_disponible, tasa_mensual, plazo)
    # Q.175/mes @ 18% / 36 meses = Q.4,830 de capital
    
    result = DecisionResult(
        action="ofrecer_monto_ajustado",
        next_state="OFERTA_AJUSTADA",
        strategy_prompt=(
            f"Cliente solicitó Q.50,000 pero su capacidad de pago es insuficiente.\n\n"
            f"SITUACIÓN:\n"
            f"- Ingreso mensual: Q.8,500\n"
            f"- Deuda actual (auto): Q.2,800/mes\n"
            f"- Score: 680 → tasa 18%, máx 35% deuda/ingreso\n"
            f"- Solicitud: Q.50,000 @ 36 meses = Q.1,811/mes\n"
            f"- Deuda total proyectada: Q.4,611/mes (54% de ingreso) ❌\n"
            f"- Límite: 35% de ingreso = Q.2,975/mes\n"
            f"- Capacidad real: Q.2,975 - Q.2,800 (deuda actual) = Q.175/mes\n"
            f"- Monto máximo aprobable: Q.4,830 @ 36 meses\n\n"
            f"NO digas 'no califica' directamente. Usa enfoque constructivo:\n\n"
            f"'{ctx.client_name}, basándome en su ingreso actual y su crédito "
            f"de auto vigente, el monto que puedo ofrecerle en este momento es "
            f"de Q.4,830 en 36 meses, con una cuota mensual de Q.175.\n\n"
            f"La tasa es del 18% anual según su perfil crediticio.\n\n"
            f"Si necesita Q.50,000, tenemos dos alternativas:\n"
            f"1. Esperar a liquidar una parte mayor de su crédito de auto "
            f"   (en 12 meses su capacidad aumentaría)\n"
            f"2. Considerar un plazo más largo si su empresa lo aprueba "
            f"   (hasta 48 meses con ingreso adicional demostrable)\n\n"
            f"¿Le interesa proceder con los Q.4,830, o prefiere que evaluemos "
            f"otras opciones?'"
        ),
        variables={
            "monto_solicitado": 50000,
            "monto_aprobable": 4830,
            "razon_ajuste": "capacidad_pago_insuficiente",
            "cuota_mensual": 175,
            "tasa_anual": 18.0,
            "plazo_meses": 36,
            "relacion_deuda_ingreso_actual": "51%",
            "relacion_deuda_ingreso_limite": "35%",
            "deuda_actual_mensual": 2800
        },
        needs_llm=True,
        path="llm_fallback"
    )

elif monto_solicitado > monto_max_aprobable:
    # Cliente pidió Q.50,000 pero score solo permite Q.42,500
    # PERO capacidad de pago SÍ alcanza
    # Ofrecer monto máximo por score
    
    cuota_monto_max = calcular_cuota(monto_max_aprobable, tasa_mensual, plazo)
    # Q.42,500 @ 18% / 36 meses = Q.1,539/mes
    
    result = DecisionResult(
        action="ofrecer_monto_maximo_score",
        next_state="OFERTA_AJUSTADA",
        strategy_prompt=(
            f"Cliente solicitó Q.50,000 pero su score (680) solo permite Q.42,500.\n\n"
            f"SU capacidad de pago SÍ alcanza (Q.1,539/mes es viable), pero las "
            f"políticas de riesgo limitan el monto por score.\n\n"
            f"Presenta la oferta de forma positiva:\n\n"
            f"'{ctx.client_name}, revisé su perfil y tengo muy buenas noticias: "
            f"su solicitud fue PRE-APROBADA por Q.42,500 en 36 meses.\n\n"
            f"Su cuota sería de Q.1,539 mensuales con tasa del 18% anual.\n\n"
            f"Sé que solicitó Q.50,000. La diferencia de Q.7,500 se debe a que "
            f"nuestro análisis de riesgo considera varios factores además del ingreso.\n\n"
            f"Lo positivo es que si mantiene un buen historial de pago en este "
            f"crédito, en 12-18 meses puede solicitar un incremento o un segundo "
            f"crédito para completar lo que necesita.\n\n"
            f"¿Le interesa proceder con los Q.42,500 pre-aprobados?'"
        ),
        variables={
            "monto_solicitado": 50000,
            "monto_preaprobado": 42500,
            "diferencia": 7500,
            "razon_ajuste": "limite_score_crediticio",
            "cuota_mensual": 1539,
            "tasa_anual": 18.0,
            "plazo_meses": 36,
            "posibilidad_incremento_futuro": True,
            "meses_para_incremento": 12
        },
        needs_llm=True,
        path="llm_fallback"
    )

else:
    # Todo OK: monto solicitado dentro de límites y capacidad suficiente
    
    cuota_calculada = calcular_cuota(monto_solicitado, tasa_mensual, plazo)
    # Q.50,000 @ 18% / 36 meses = Q.1,811/mes (pero este caso no aplica, ya validamos arriba)
    
    result = DecisionResult(
        action="aprobar_solicitud",
        next_state="CONFIRMAR_CREDITO",
        script_override=(
            f"Excelente noticia, {ctx.client_name}. Su solicitud de Q.{monto_solicitado:,.0f} "
            f"fue PRE-APROBADA.\n\n"
            f"Los términos son:\n"
            f"- Monto: Q.{monto_solicitado:,.0f}\n"
            f"- Plazo: {plazo} meses\n"
            f"- Tasa: {perfil['tasa_anual']*100:.0f}% anual\n"
            f"- Cuota mensual: Q.{cuota_calculada:,.2f}\n\n"
            f"Para finalizar necesito que me confirme:\n"
            f"1. ¿Estos términos le funcionan?\n"
            f"2. ¿En qué cuenta bancaria desea recibir el desembolso?"
        ),
        variables={
            "preaprobado": True,
            "monto_aprobado": monto_solicitado,
            "cuota_mensual": cuota_calculada,
            "tasa_anual": perfil["tasa_anual"] * 100,
            "plazo_meses": plazo,
            "costo_total": cuota_calculada * plazo,
            "intereses_totales": (cuota_calculada * plazo) - monto_solicitado
        },
        events=[{
            "event_type": "CREDIT_PRE_APPROVED",
            "amount": monto_solicitado,
            "rate": perfil["tasa_anual"],
            "score": score
        }],
        needs_llm=False,
        path="fast_path"
    )
```

**Valor:**
- ✅ Tasa diferenciada por score (680 → 18%, no 15% genérico)
- ✅ Valida límites de monto por score (5x ingreso para score 680)
- ✅ Valida capacidad de pago (considera deudas existentes)
- ✅ Calcula cuota exacta con fórmula financiera correcta
- ✅ Detecta si cliente NO puede por capacidad → calcula monto ajustado
- ✅ Detecta si cliente NO puede por score → ofrece monto máximo permitido
- ✅ Explica constructivamente por qué no se aprueba monto completo
- ✅ Ofrece path para aumentar crédito futuro (incentivo a buen pago)

---

## COBRANZA: Escalación por días de mora crecientes

### Escenario 5: Estrategia diferenciada mora 15 vs 30 vs 60+ días

**Cliente en mora 15 días:**
```python
# Decision Engine asigna estrategia suave
strategy = "primer_contacto_empatico"
opciones = ["pago_total", "pago_minimo", "fraccionamiento"]
tono = "profesional_amable"
descuento_pronto_pago = 0.05  # 5% si paga en 48h
```

**Cliente en mora 60 días:**
```python
# Decision Engine asigna estrategia firme
strategy = "cobranza_prejuridica"
opciones = ["pago_total_obligatorio", "pago_40_pct_minimo"]  # NO fraccionamiento
tono = "firme_sin_negociacion"
descuento_pronto_pago = 0  # Sin descuentos
advertencia_legal = True  # Mencionar posible acción legal
dias_para_evitar_legal = 10
```

**Valor:** Estrategia automática según gravedad, sin que agente tenga que decidir.

---

## Resumen del Valor en tus Campañas

| Tu Campaña | Sin Decision Engine | Con Decision Engine |
|------------|---------------------|---------------------|
| **BAM Primer Contacto** | LLM ofrece pago total sin considerar mora | Engine decide total vs mínimo según días + segmento |
| **BAM Promesa Rota** | LLM acepta nueva promesa vaga | Engine detecta patrón mala fe → escala a supervisor |
| **Ficohsa Tarjetas** | LLM recomienda cualquier tarjeta | Engine valida elegibilidad por ingreso → solo ofrece lo viable |
| **Créditos** | LLM da tasa genérica | Engine calcula tasa por score + valida capacidad de pago |

El Decision Engine es tu **capa de inteligencia de negocio** que:
1. Valida reglas ANTES de que el LLM hable
2. Calcula montos/tasas/descuentos con matemática exacta
3. Detecta patrones de comportamiento (promesas rotas, "ya pagué" falsos)
4. Escala automáticamente cuando debe (mala fe, alto riesgo)
5. Ajusta estrategia según contexto (mora, score, historial)

¿Quieres que profundice en algún escenario específico o agregue más casos de uso?
