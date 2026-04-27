# Decision Engine + LLM — Casos de Uso Multi-Dominio (Colaboración Real)

> **Principio:** Engine valida/calcula/decide QUÉ → LLM conversa/adapta/decide CÓMO

## Dominio: VENTAS DE SERVICIOS

### Escenario 1: Cross-selling inteligente basado en productos actuales

**Cliente:** "¿Qué otros servicios tienen?"

**Con LLM solo:**
```
El LLM ve en el prompt: "Tenemos Internet 100 Mbps, TV Premium, Telefonía"
LLM responde: "Tenemos planes de Internet hasta 500 Mbps y TV Premium con HBO"

❌ No sabe que el cliente YA tiene Internet 100 Mbps
❌ No sabe que el cliente rechazó upgrade hace 2 semanas
❌ Ofrece servicios sin validar compatibilidad técnica de zona
❌ No aplica descuento por bundle que SÍ le corresponde
```

**Con Decision Engine + LLM:**

**1. Engine valida y calcula:**
```python
ctx = SessionContext(
    customer_id="C12345",
    current_services=["internet_100mbps", "telefonia_basica"],
    zona_tecnica="ZONA_A",  # Fibra disponible
    segmento="MASS_MARKET",
    rechazo_reciente={
        "servicio": "internet_upgrade",
        "fecha": "2024-04-01",
        "razon": "precio"
    },
    antiguedad_meses=18
)

# Engine DECIDE qué ofrecer:
# 1. Cliente tiene Internet + Telefonía pero NO TV → ofrecer TV
# 2. Zona A = fibra disponible → puede upgradar a 500 Mbps
# 3. Rechazó upgrade hace 2 semanas por precio → NO insistir en Internet
# 4. Antigüedad >12 meses + 2 servicios → descuento 15% en 3er servicio
# 5. Bundle Internet+TV+Telefonía → descuento adicional 10%

# Engine CALCULA descuentos:
tv_price_base = 180
descuento_antiguedad = 0.15
descuento_bundle_total = 0.25
precio_tv_con_descuento = 180 * (1 - 0.15) = 153
nueva_mensualidad_total = (300 + 150 + 153) = 603  # Ajustada con bundle

result = engine.resolve(ctx)
# → {
#     action: "ofrecer_tv_con_bundle",
#     needs_llm: True,  # ← LLM conversará
#     
#     # DATOS exactos para el LLM:
#     variables: {
#         "servicio_recomendado": "TV Premium",
#         "tv_price_base": 180,
#         "tv_price_con_descuento": 153,
#         "descuento_antiguedad": "15%",
#         "descuento_bundle_total": "25%",
#         "nueva_mensualidad": 603,
#         "mensualidad_actual": 450,
#         "ahorro_vs_sin_descuento": 177,
#         "canales_incluidos": 150
#     },
#     
#     # ESTRATEGIA para el LLM:
#     strategy_prompt: """
#         Cliente tiene Internet + Telefonía. Rechazó upgrade Internet hace
#         2 semanas por precio. NO vuelvas a ofrecer Internet.
#         
#         Recomienda TV Premium como complemento perfecto:
#         - Precio base Q.180, con descuentos Q.153
#         - Resalta ahorro por antigüedad (4 años con nosotros)
#         - Enfatiza bundle: paquete completo con descuento total 25%
#         
#         Si cliente pregunta por upgrade Internet:
#         "Tenemos opciones de upgrade. ¿Le gustaría que lo revisemos después
#          de tener el paquete completo? Así vemos si necesita más velocidad."
#     """
# }
```

**2. LLM genera conversación natural:**
```
Agente: "Veo que tiene Internet y Telefonía con nosotros. Le tengo
         una excelente opción: TV Premium con 150 canales.
         
         Como ya tiene dos servicios y 18 meses con nosotros, le
         aplicamos descuentos especiales. La TV le saldría en Q.153
         mensuales en lugar de Q.180.
         
         Su nueva mensualidad total sería Q.603 en lugar de Q.780
         si los contratara por separado. ¿Le interesa?"

[LLM adapta según respuesta]

Cliente: "¿Y no tienen upgrade de Internet más rápido?"

Agente: [LLM maneja con info del Engine]
        "Sí tenemos opciones de upgrade a 500 Mbps. ¿Qué tal si
         primero completamos su paquete con la TV y después evaluamos
         si necesita más velocidad? Así aprovecha todos los descuentos
         del bundle completo."

Cliente: "Ok, vamos con la TV entonces"

Agente: "Perfecto, procedo con TV Premium..."
```

**Valor:**
- ✅ Engine: Identifica qué ofrecer (TV, no Internet rechazado)
- ✅ Engine: Calcula descuentos exactos (15% + 10% bundle)
- ✅ Engine: Valida disponibilidad técnica
- ✅ LLM: Presenta oferta de forma atractiva
- ✅ LLM: Maneja objeción sobre Internet sin insistir
- ✅ LLM: Adapta según interés del cliente

---

### Escenario 2: Pricing dinámico por volumen y estacionalidad

**Cliente (empresa):** "¿Cuánto costaría agregar 20 líneas móviles?"

**Con LLM solo:**
```
LLM: "Nuestro plan corporativo de 5GB es Q.120 por línea,
      así que 20 líneas serían Q.2,400 mensuales"

❌ No aplicó descuento por volumen (>15 líneas = 20% off)
❌ No consideró que es temporada de promociones (Q2 = 10% adicional)
❌ No validó que cliente ya tiene 30 líneas → descuento de lealtad
❌ No ofreció upgrade a plan superior con mejor costo por GB
```

**Con Decision Engine + LLM:**

**1. Engine calcula pricing complejo:**
```python
ctx = SessionContext(
    customer_id="CORP-5421",
    lineas_actuales=30,
    nuevas_lineas=20,
    plan_actual="corporativo_5gb",
    mes_actual=4,  # Abril = Q2
    segmento="CORPORATE",
    facturacion_mensual_actual=3600
)

# Engine evalúa reglas de pricing:
rules = [
    # Descuento por volumen
    {"lineas_totales": ">= 50", "descuento_volumen": 0.20},
    {"lineas_totales": ">= 25", "descuento_volumen": 0.15},
    {"lineas_totales": ">= 15", "descuento_volumen": 0.10},
    
    # Promoción estacional
    {"mes_in": [4,5,6], "descuento_q2": 0.10},
    
    # Lealtad corporativa
    {"antiguedad_meses": ">= 24", "descuento_lealtad": 0.05},
    
    # Upgrade sugerido
    {"plan_actual": "5gb", "lineas": ">= 50", "plan_sugerido": "10gb_unlimited"}
]

# Cálculos:
lineas_totales = 30 + 20 = 50
precio_base_linea = 120
precio_base_20_lineas = 120 * 20 = 2400

# Aplicar descuentos acumulativos:
descuento_volumen = 0.20  # 50 líneas >= 50
descuento_q2 = 0.10
descuento_lealtad = 0.05
descuento_total = 0.35

precio_con_descuento = 2400 * (1 - 0.35) = 1560

# Oportunidad de upgrade:
plan_10gb_precio_base = 150 * 50 = 7500
plan_10gb_con_descuentos = 7500 * (1 - 0.35) = 4875
plan_actual_total = 3600 + 1560 = 5160

ahorro_upgrade = 5160 - 4875 = 285

result = engine.resolve(ctx)
# → strategy_prompt (needs_llm=True):
#   "Cliente corporativo con 30 líneas quiere agregar 20 más.
#    
#    OPCIÓN A (mantener plan 5GB):
#    - 20 líneas adicionales: Q.1,560/mes (35% descuento aplicado)
#    - Total facturación: Q.5,160/mes
#    
#    OPCIÓN B (upgrade a 10GB ilimitado para todas las 50 líneas):
#    - 50 líneas plan premium: Q.4,875/mes (35% descuento aplicado)
#    - Total facturación: Q.4,875/mes
#    - AHORRO vs Opción A: Q.285/mes + doble de datos
#    
#    RECOMENDACIÓN: Presenta Opción B como mejor valor. Cliente
#    obtiene más datos, ahorra dinero, y simplifica administración.
#    Menciona que descuentos incluyen: volumen (20%), Q2 promo (10%),
#    lealtad corporativa (5%)."
```

**Valor:**
- ✅ Cálculos exactos con múltiples descuentos acumulativos
- ✅ Detecta oportunidad de upsell con mejor ROI para el cliente
- ✅ Considera estacionalidad (promo Q2)
- ✅ Reconoce lealtad y la recompensa automáticamente
- ✅ LLM recibe números exactos y estrategia clara de venta

---

## Dominio: SERVICIO AL CLIENTE

### Escenario 3: Enrutamiento inteligente por gravedad + historial

**Cliente:** "Mi Internet lleva 3 días sin funcionar y trabajo desde casa"

**Con LLM solo:**
```
LLM: "Lamento mucho el inconveniente. ¿Ha intentado reiniciar el módem?"

❌ No detecta que el problema lleva 3 días (no es reinicio de módem)
❌ No sabe que cliente ya llamó hace 2 días y le dijeron lo mismo
❌ No valida que cliente es Premium (SLA de 4 horas)
❌ No escala automáticamente a técnico cuando debería
❌ No verifica si hay problema masivo en su zona
```

**Con Decision Engine:**
```python
ctx = SessionContext(
    customer_id="C78965",
    problema="internet_sin_servicio",
    dias_reportado=3,
    segmento="PREMIUM",
    trabajo_desde_casa=True,
    intentos_solucion_previos=[
        {"fecha": "2024-04-14", "accion": "reinicio_modem", "resuelto": False},
        {"fecha": "2024-04-15", "accion": "cambio_dns", "resuelto": False}
    ],
    zona="ZONA_NORTE_GT",
    sla_contractual_horas=4
)

# Engine evalúa reglas de escalación:
reglas_escalacion = [
    # Gravedad por impacto
    {
        "condiciones": {
            "trabajo_desde_casa": True,
            "dias_sin_servicio": ">= 1"
        },
        "gravedad": "ALTA",
        "sla_override": 2  # 2 horas
    },
    
    # Escalación por intentos fallidos
    {
        "condiciones": {
            "intentos_previos": ">= 2",
            "resuelto": False
        },
        "accion": "ESCALAR_TECNICO",
        "prioridad": "URGENTE"
    },
    
    # SLA por segmento
    {
        "condiciones": {"segmento": "PREMIUM"},
        "sla_horas": 4,
        "compensacion_por_incumplimiento": "credito_50_pct"
    },
    
    # Verificación de problemas masivos
    {
        "condiciones": {"zona": "ZONA_NORTE_GT"},
        "check": "problemas_masivos_activos"
    }
]

# Verificar problemas masivos en zona
problemas_zona = verificar_incidencias(ctx.zona)
# → {"zona": "ZONA_NORTE_GT", "incidencias_activas": 0}

# Calcular horas desde primer reporte
horas_sin_servicio = 72  # 3 días
sla_incumplido = horas_sin_servicio > ctx.sla_contractual_horas

# Compensación por SLA incumplido
if sla_incumplido and ctx.segmento == "PREMIUM":
    credito_mensualidad = ctx.facturacion_mensual * 0.50
    
result = engine.resolve(ctx)
# → escalation: {
#     "target": "TECNICO_NIVEL_2",
#     "priority": "URGENTE",
#     "reason": "3_dias_sin_servicio_premium_sla_incumplido",
#     "context": {
#         "intentos_previos": 2,
#         "trabajo_desde_casa": True,
#         "sla_incumplido_horas": 68
#     }
# }
#
# variables: {
#   "credito_aplicado": 275,  # 50% de mensualidad
#   "ticket_priority": "URGENTE",
#   "eta_tecnico": "2_horas"
# }
#
# script_override:
#   "Entiendo la gravedad de su situación, especialmente porque trabaja
#    desde casa. Veo que ya intentamos soluciones básicas sin éxito.
#    
#    Le estoy escalando AHORA MISMO con un técnico especializado que
#    llegará a su domicilio en máximo 2 horas. Su ticket es URGENTE.
#    
#    Además, como cliente Premium y por el incumplimiento de nuestro SLA,
#    le aplicaré un crédito de Q.275 en su próxima factura (50% de su
#    mensualidad). Su número de ticket es #89654.
#    
#    ¿Le parece bien que el técnico llegue entre 2:00 PM y 4:00 PM?"
```

**Valor:**
- ✅ Detecta automáticamente gravedad (trabajo desde casa + 3 días)
- ✅ No pierde tiempo en troubleshooting básico (ya se intentó 2 veces)
- ✅ Escala inmediatamente a técnico con contexto completo
- ✅ Calcula y aplica compensación por SLA incumplido
- ✅ Verifica problemas masivos en zona antes de enviar técnico
- ✅ Respuesta determinística para situación crítica

---

### Escenario 4: Políticas de devolución con validaciones complejas

**Cliente:** "Quiero devolver esta TV que compré, no me gustó"

**Con LLM solo:**
```
LLM: "Claro, puede devolverla dentro de 30 días sin problema"

❌ No validó si pasaron los 30 días (compró hace 45 días)
❌ No verificó si el producto fue en promoción especial (no retornable)
❌ No chequeó si el empaque está sellado (requisito para electrónicos)
❌ No validó método de pago (efectivo no retornable, tarjeta sí)
❌ No consideró que es su 3ra devolución en 60 días (posible abuso)
```

**Con Decision Engine:**
```python
ctx = SessionContext(
    customer_id="C45123",
    producto="TV_SAMSUNG_55_QLED",
    fecha_compra="2024-03-01",
    dias_desde_compra=45,
    metodo_pago="tarjeta_credito",
    monto=12500,
    promocion_especial=False,  # No fue Black Friday ni oferta especial
    empaque_sellado=False,  # Cliente abrió la caja
    categoria="ELECTRONICA",
    devoluciones_ultimos_60_dias=2,  # Ya devolvió 2 productos
    razon_devolucion="no_me_gusto"
)

# Engine evalúa políticas de devolución:
politicas = {
    # Ventana de devolución
    "electronica": {
        "dias_max": 30,
        "empaque_sellado_requerido": True,
        "restocking_fee": 0.15  # 15% si está abierto
    },
    
    # Restricciones por método de pago
    "efectivo": {"retornable": False},
    "tarjeta_credito": {"retornable": True, "reembolso_dias": 7},
    "tarjeta_debito": {"retornable": True, "reembolso_dias": 14},
    
    # Promociones especiales
    "black_friday": {"retornable": False},
    "clearance": {"retornable": False},
    "regular": {"retornable": True},
    
    # Fraud detection
    "max_devoluciones_60_dias": 3,
    "bandera_roja": {
        "devoluciones": ">= 3",
        "accion": "requiere_aprobacion_supervisor"
    }
}

# Evaluación:
ventana_valida = ctx.dias_desde_compra <= 30  # False (45 días)
empaque_ok = ctx.empaque_sellado  # False
metodo_pago_valido = ctx.metodo_pago != "efectivo"  # True
bandera_roja = ctx.devoluciones_ultimos_60_dias >= 3  # False (solo 2)

if not ventana_valida:
    result = DecisionResult(
        action="denegar_devolucion",
        next_state="EXPLICAR_POLITICA",
        script_override=(
            f"Entiendo su situación. Sin embargo, nuestra política de devoluciones "
            f"para electrónicos es de 30 días desde la compra. Veo que usted adquirió "
            f"este producto el {ctx.fecha_compra}, hace {ctx.dias_desde_compra} días, "
            f"lo cual excede el plazo establecido.\n\n"
            f"Lo que sí puedo ofrecerle es:\n"
            f"1. Gestionar una garantía si el producto tiene algún defecto técnico\n"
            f"2. Contactarle con el fabricante para soporte técnico\n"
            f"3. Orientarle sobre cómo aprovechar mejor las funciones del TV\n\n"
            f"¿Alguna de estas opciones le ayudaría?"
        ),
        variables={
            "devolucion_aprobada": False,
            "razon_rechazo": "fuera_de_ventana_30_dias",
            "dias_excedidos": 15,
            "alternativas_ofrecidas": ["garantia", "soporte_fabricante", "capacitacion"]
        },
        needs_llm=False,
        path="fast_path"
    )

elif not empaque_ok:
    # Devolver con restocking fee
    restocking_fee = ctx.monto * 0.15
    monto_reembolso = ctx.monto - restocking_fee
    
    result = DecisionResult(
        action="aprobar_con_restocking_fee",
        next_state="CONFIRMAR_DEVOLUCION",
        script_override=(
            f"Sí puedo procesar su devolución. Como el empaque ya fue abierto, "
            f"aplicamos una tarifa de reposición del 15%, que es Q.{restocking_fee:,.2f}. "
            f"Su reembolso sería de Q.{monto_reembolso:,.2f}, el cual se acreditará "
            f"a su tarjeta en 7 días hábiles.\n\n"
            f"Para proceder, necesito que traiga:\n"
            f"- La TV con todos sus accesorios\n"
            f"- Su factura original\n"
            f"- Identificación válida\n\n"
            f"¿Está de acuerdo con proceder con estos términos?"
        ),
        variables={
            "devolucion_aprobada": True,
            "restocking_fee": restocking_fee,
            "monto_reembolso": monto_reembolso,
            "dias_reembolso": 7,
            "requisitos": ["producto_completo", "factura", "identificacion"]
        },
        needs_llm=False,
        path="fast_path"
    )
```

**Valor:**
- ✅ Aplica política exacta según categoría de producto
- ✅ Valida múltiples condiciones (días, empaque, método pago)
- ✅ Calcula restocking fee automáticamente
- ✅ Detecta patrones de abuso (múltiples devoluciones)
- ✅ Ofrece alternativas cuando no procede devolución
- ✅ Respuesta consistente y auditable

---

## Dominio: RETENCIÓN DE CLIENTES

### Escenario 5: Contraoferta inteligente según motivo de cancelación

**Cliente:** "Quiero cancelar mi servicio"

**Con LLM solo:**
```
LLM: "Lamento que quiera irse. ¿Puedo ofrecerle un 20% de descuento
      para que se quede con nosotros?"

❌ No preguntó el motivo de cancelación antes de hacer oferta
❌ Ofrece descuento cuando el problema podría no ser precio
❌ No sabe cuánto margen tiene para negociar (¿20% es rentable?)
❌ No valida si cliente es rentable (¿vale la pena retenerlo?)
❌ No considera que ya tuvo descuento hace 3 meses
```

**Con Decision Engine:**
```python
ctx = SessionContext(
    customer_id="C99887",
    segmento="CONSUMER",
    antiguedad_meses=48,
    servicios=["internet_200mbps", "tv_premium"],
    facturacion_mensual=450,
    margen_mensual=180,  # 40% margen
    descuentos_ultimos_12_meses=[
        {"fecha": "2024-01-15", "tipo": "retencion", "descuento_pct": 15}
    ],
    quejas_ultimos_6_meses=0,
    razon_cancelacion=None,  # Aún no se preguntó
    intent="solicita_cancelacion",
    lifetime_value=21600  # 48 meses * 450 = Q.21,600
)

# PRIMER PASO: Siempre preguntar motivo antes de hacer oferta
result = engine.resolve(ctx)
# → needs_llm=True
# → strategy_prompt:
#   "Cliente solicita cancelación. CRÍTICO: NO hagas ninguna oferta todavía.
#    
#    PRIMERO pregunta: '¿Puedo saber qué lo motivó a tomar esta decisión?'
#    
#    Escucha activamente. Los motivos más comunes son:
#    - PRECIO: 'Está muy caro', 'No me alcanza', 'Encontré más barato'
#    - SERVICIO: 'Muchas fallas', 'Mala atención', 'Internet lento'
#    - COMPETENCIA: 'Me ofrecieron mejor plan', 'Competidor tiene X'
#    - MUDANZA: 'Me cambio de casa', 'Me voy del país'
#    - NO USA: 'Ya no lo necesito', 'No lo uso'
#    
#    Una vez identifiques el motivo, ESPERA a que el Decision Engine
#    te dé la estrategia específica de retención. NO improvises ofertas."

# ──────────────────────────────────────────────────────────────
# SEGUNDO TURNO: Cliente responde "Está muy caro"
# ──────────────────────────────────────────────────────────────

ctx_turno2 = SessionContext(
    ...todos los datos anteriores...,
    razon_cancelacion="precio",
    intent="confirma_motivo_precio"
)

# Engine evalúa estrategia de retención por motivo:
estrategias_retencion = {
    "precio": {
        # Validar si cliente es rentable
        "min_margen_mensual": 100,  # Mínimo para ofrecer descuento
        "max_descuento_pct": 0.25,  # Máximo 25% de descuento
        
        # Revisar descuentos recientes
        "cooldown_dias": 180,  # 6 meses entre descuentos de retención
        
        # Calcular oferta
        "prioridad_ofertas": [
            {"tipo": "downgrade", "desc": "Plan más económico sin perder servicio"},
            {"tipo": "descuento_temporal", "duracion_meses": 6},
            {"tipo": "descuento_permanente", "max_pct": 15}
        ]
    },
    
    "servicio": {
        # No ofrecer descuento, arreglar el problema
        "accion": "escalar_tecnico",
        "compensacion": "credito_mes_gratis",
        "prioridad": "URGENTE"
    },
    
    "competencia": {
        # Match de oferta competitiva (si es rentable)
        "solicitar": "detalles_oferta_competencia",
        "match_si_rentable": True,
        "agregar_diferenciador": ["servicio_cliente_24_7", "sin_permanencia"]
    },
    
    "mudanza": {
        # No retener, facilitar migración o pausa
        "ofrecer": ["transferir_servicio", "pausar_3_meses"],
        "no_ofrecer_descuento": True
    },
    
    "no_usa": {
        # Downgrade a plan más básico
        "ofrecer": "plan_basico_economico",
        "resaltar": "mantener_numero_telefono"
    }
}

# Cliente dijo PRECIO
margen_actual = ctx.margen_mensual  # Q.180
ultimo_descuento_dias = (datetime.now() - datetime(2024, 1, 15)).days  # ~90 días

# Validaciones:
puede_ofrecer_descuento = (
    margen_actual >= 100  # ✅ Margen suficiente
    and ultimo_descuento_dias >= 180  # ❌ Solo 90 días desde último descuento
)

if not puede_ofrecer_descuento:
    # No puede dar más descuento, ofrecer downgrade
    plan_alternativo = {
        "nombre": "Internet 100 Mbps + TV Básico",
        "precio": 320,  # vs 450 actual
        "ahorro_mensual": 130,
        "margen": 128  # Aún rentable
    }
    
    result = DecisionResult(
        action="ofrecer_downgrade",
        next_state="CONFIRMAR_RETENCION",
        script_override=(
            f"Entiendo que el precio es una preocupación. Veo que hace 3 meses "
            f"ya le aplicamos un descuento del 15%, por lo que en este momento "
            f"no puedo ofrecerle un descuento adicional.\n\n"
            f"Sin embargo, lo que SÍ puedo hacer es ajustar su plan a uno más "
            f"económico que se adapte mejor a su presupuesto:\n\n"
            f"Plan alternativo:\n"
            f"- Internet 100 Mbps (suficiente para streaming y trabajo)\n"
            f"- TV Básica (80 canales principales)\n"
            f"- Precio: Q.320/mes (ahorra Q.130 mensuales)\n"
            f"- Sin penalidad, sin costo de cambio\n\n"
            f"Esto le permitiría quedarse con nosotros, mantener su antigüedad "
            f"de 4 años, y ajustarse a su presupuesto. ¿Le gustaría este plan?"
        ),
        variables={
            "plan_propuesto": "internet_100_tv_basica",
            "precio_nuevo": 320,
            "precio_actual": 450,
            "ahorro_mensual": 130,
            "ahorro_anual": 1560,
            "mantiene_internet": True,
            "mantiene_tv": True,
            "razon_no_descuento": "descuento_reciente_90_dias"
        },
        needs_llm=False,
        path="fast_path"
    )

# ──────────────────────────────────────────────────────────────
# VARIANTE: Si último descuento fue hace >6 meses
# ──────────────────────────────────────────────────────────────

elif puede_ofrecer_descuento:
    # Calcular descuento máximo manteniendo rentabilidad
    margen_min_aceptable = 100
    descuento_max_quetzales = margen_actual - margen_min_aceptable  # 180 - 100 = 80
    descuento_max_pct = descuento_max_quetzales / ctx.facturacion_mensual  # 80/450 = 17.7%
    
    # Redondear a 15% (conservador)
    descuento_ofrecido_pct = 0.15
    descuento_ofrecido_quetzales = ctx.facturacion_mensual * descuento_ofrecido_pct  # 67.5
    nuevo_precio = ctx.facturacion_mensual - descuento_ofrecido_quetzales  # 382.5
    nuevo_margen = margen_actual - descuento_ofrecido_quetzales  # 112.5
    
    result = DecisionResult(
        action="ofrecer_descuento_temporal",
        next_state="CONFIRMAR_RETENCION",
        script_override=(
            f"Entiendo perfectamente. Valoro mucho sus 4 años con nosotros y "
            f"quiero encontrar una solución.\n\n"
            f"Lo que puedo ofrecerle es un descuento especial del 15% por los "
            f"próximos 6 meses. Su nueva mensualidad sería de Q.382.50 en lugar "
            f"de Q.450. Eso representa un ahorro de Q.405 en este semestre.\n\n"
            f"Después de 6 meses, revisamos juntos su plan y vemos cómo continuar. "
            f"¿Le parece bien esta opción?"
        ),
        variables={
            "descuento_pct": 15,
            "descuento_quetzales": 67.50,
            "precio_nuevo": 382.50,
            "duracion_meses": 6,
            "ahorro_semestre": 405,
            "margen_nuevo": 112.50,
            "rentable": True,
            "motivo_retencion": "cliente_antiguo_4_anos"
        },
        events=[{
            "event_type": "RETENTION_OFFER_MADE",
            "offer_type": "descuento_temporal",
            "discount_pct": 15,
            "duration_months": 6,
            "customer_ltv": 21600
        }],
        needs_llm=False,
        path="fast_path"
    )
```

**Valor:**
- ✅ NUNCA hace oferta sin entender el motivo primero
- ✅ Estrategia diferenciada por motivo (precio ≠ servicio ≠ mudanza)
- ✅ Valida rentabilidad antes de ofrecer descuento
- ✅ Respeta cooldown de descuentos (no puede dar descuento cada mes)
- ✅ Ofrece alternativas cuando no puede dar descuento
- ✅ Calcula margen post-descuento para asegurar rentabilidad
- ✅ Eventos para tracking de efectividad de retención

---

## Dominio: ONBOARDING REGULADO

### Escenario 6: Apertura de cuenta bancaria con validaciones KYC

**Cliente:** "Quiero abrir una cuenta de ahorros"

**Con LLM solo:**
```
LLM: "¡Excelente! Es muy sencillo. ¿Me puede dar su nombre completo?"

❌ No validó si cliente es mayor de 18 años
❌ No preguntó país de residencia fiscal (FATCA/CRS obligatorio)
❌ No verificó si es PEP (Persona Expuesta Políticamente)
❌ No validó si tiene restricciones en listas de sanciones
❌ No siguió orden obligatorio de pasos KYC por regulación
```

**Con Decision Engine:**
```python
ctx = SessionContext(
    customer_id=None,  # Cliente nuevo
    tipo_cuenta_solicitada="ahorros",
    intent="solicitar_apertura_cuenta",
    pais_llamada="GT",  # Guatemala
    datos_recopilados={},
    pasos_kyc_completados=[]
)

# Engine carga flujo KYC obligatorio por regulación:
flujo_kyc_obligatorio = [
    {
        "paso": 1,
        "nombre": "validar_elegibilidad",
        "campos_requeridos": ["edad", "residencia_fiscal", "nacionalidad"],
        "validaciones": {
            "edad": {"min": 18, "max": 100},
            "nacionalidades_restringidas": ["KP", "IR", "SY"],  # Corea del Norte, Irán, Siria
            "requiere_presencia_fisica": ["US", "CA"]  # USA y Canadá por FATCA
        }
    },
    {
        "paso": 2,
        "nombre": "screening_listas",
        "checks": ["OFAC", "ONU", "UE", "PEP_local"],
        "automatico": True,
        "tiempo_max_segundos": 5
    },
    {
        "paso": 3,
        "nombre": "recopilar_datos_personales",
        "campos_requeridos": [
            "nombre_completo",
            "fecha_nacimiento",
            "dpi",  # DPI en Guatemala
            "direccion_completa",
            "telefono",
            "correo"
        ]
    },
    {
        "paso": 4,
        "nombre": "origen_fondos",
        "campos_requeridos": ["ocupacion", "ingreso_mensual_rango", "origen_fondos"],
        "validaciones": {
            "ocupaciones_alto_riesgo": ["casa_cambio", "joyeria", "casino"],
            "requiere_documentacion_adicional": ["empresario", "ejecutivo_senior"]
        }
    },
    {
        "paso": 5,
        "nombre": "firma_documentos",
        "documentos": ["contrato_cuenta", "terminos_condiciones", "aviso_privacidad"],
        "firma_digital": True
    }
]

# PASO 1: Validar elegibilidad ANTES de recopilar datos
result = engine.resolve(ctx)
# → strategy_prompt:
#   "Cliente quiere abrir cuenta de ahorros. CRÍTICO: Sigue el orden KYC obligatorio.
#    
#    PASO 1 - Validación de Elegibilidad (PRIMERO):
#    Pregunta en este ORDEN EXACTO:
#    1. '¿Me puede confirmar su edad?' (mínimo 18 años)
#    2. '¿Es usted residente fiscal de Guatemala o de otro país?'
#    3. '¿Cuál es su nacionalidad?'
#    
#    NO preguntes nombre, DPI ni dirección todavía. Primero validamos elegibilidad.
#    
#    Si responde:
#    - Edad <18: 'Para abrir cuenta necesita ser mayor de edad. Puede abrir cuenta
#                 con un padre/tutor como co-titular.'
#    - Residencia fiscal USA/Canadá: 'Por regulación internacional, clientes
#                 residentes fiscales de USA/Canadá deben abrir cuenta en sucursal.'
#    - Nacionalidad Corea del Norte/Irán/Siria: 'Por restricciones regulatorias,
#                 no podemos procesar su solicitud en este momento.'
#    
#    Si TODO es válido, di: 'Perfecto, cumple con los requisitos. Ahora sí
#    procedemos con sus datos personales.'"

# ──────────────────────────────────────────────────────────────
# Cliente responde: "Tengo 32 años, soy guatemalteco, vivo en Guatemala"
# ──────────────────────────────────────────────────────────────

ctx_paso2 = SessionContext(
    ...
    datos_recopilados={
        "edad": 32,
        "residencia_fiscal": "GT",
        "nacionalidad": "GT"
    },
    pasos_kyc_completados=["validar_elegibilidad"]
)

# Ejecutar screening automático
screening_result = await ejecutar_screening_listas(
    nombre="",  # Aún no tenemos nombre
    nacionalidad="GT",
    residencia="GT"
)

if screening_result["alertas"]:
    # Hubo match en listas
    result = DecisionResult(
        action="rechazar_apertura",
        next_state="CIERRE_NO_ELEGIBLE",
        escalation={
            "target": "COMPLIANCE_OFFICER",
            "reason": "screening_listas_match",
            "details": screening_result
        },
        script_override=(
            "Gracias por su interés. Para completar su solicitud necesitamos "
            "una revisión adicional en sucursal. ¿Podría acercarse a nuestra "
            "agencia central con su DPI?"
        ),
        needs_llm=False
    )
else:
    # Screening limpio, continuar a datos personales
    result = DecisionResult(
        action="recopilar_datos_personales",
        next_state="DATOS_PERSONALES",
        strategy_prompt=(
            "Screening de listas aprobado. Cliente es elegible.\n\n"
            "PASO 3 - Datos Personales:\n"
            "Recopila en orden:\n"
            "1. Nombre completo (como aparece en DPI)\n"
            "2. Fecha de nacimiento (DD/MM/AAAA)\n"
            "3. Número de DPI\n"
            "4. Dirección completa (calle, número, colonia, zona, municipio)\n"
            "5. Teléfono celular\n"
            "6. Correo electrónico\n\n"
            "IMPORTANTE: NO solicites documentos escaneados por teléfono. "
            "La verificación física de DPI se hará en sucursal cuando recoja su tarjeta."
        ),
        needs_llm=True,
        variables={
            "paso_actual": "datos_personales",
            "pasos_completados": ["elegibilidad", "screening"],
            "pasos_pendientes": ["datos_personales", "origen_fondos", "firma"]
        }
    )

# ──────────────────────────────────────────────────────────────
# Datos personales recopilados, ahora origen de fondos
# ──────────────────────────────────────────────────────────────

ctx_paso4 = SessionContext(
    ...
    datos_recopilados={
        "edad": 32,
        "residencia_fiscal": "GT",
        "nacionalidad": "GT",
        "nombre": "Juan Pérez López",
        "fecha_nacimiento": "1991-08-15",
        "dpi": "1234567890101",
        "direccion": "15 Av. 7-20 Zona 10, Ciudad de Guatemala",
        "telefono": "50235551234",
        "correo": "juan.perez@email.com"
    },
    pasos_kyc_completados=["elegibilidad", "screening", "datos_personales"]
)

# PASO 4: Origen de fondos (obligatorio por antilavado)
result = DecisionResult(
    action="solicitar_origen_fondos",
    next_state="ORIGEN_FONDOS",
    strategy_prompt=(
        "Datos personales completados. CRÍTICO: Ahora origen de fondos obligatorio.\n\n"
        "PASO 4 - Origen de Fondos (Por Ley Antilavado):\n\n"
        "Explica: 'Por normativa de prevención de lavado de dinero, necesito "
        "hacerle algunas preguntas sobre su actividad económica.'\n\n"
        "Pregunta:\n"
        "1. '¿A qué se dedica?' (ocupación)\n"
        "2. '¿Cuál es su rango de ingresos mensuales?'\n"
        "   Opciones: Menos de Q.5,000 / Q.5,000-Q.15,000 / Q.15,000-Q.30,000 / "
        "   Más de Q.30,000\n"
        "3. '¿Cuál es el origen principal de sus ingresos?'\n"
        "   Opciones: Salario / Negocio propio / Rentas / Inversiones / Pensión / Otro\n\n"
        "Si responde ocupación de ALTO RIESGO (joyería, casa de cambio, casino):\n"
        "- Di: 'Perfecto. Por la naturaleza de su actividad, necesitaremos "
        "documentación adicional en sucursal: constancia de negocio y última "
        "declaración de impuestos. ¿Tiene estos documentos disponibles?'\n\n"
        "Si todo OK, continúa a firma de documentos."
    ),
    needs_llm=True,
    variables={
        "paso_actual": "origen_fondos",
        "documentos_adicionales_requeridos": False
    }
)
```

**Valor:**
- ✅ Flujo KYC obligatorio en orden correcto (no salteable)
- ✅ Screening automático en listas de sanciones
- ✅ Detecta ocupaciones de alto riesgo (requieren docs adicionales)
- ✅ Valida elegibilidad ANTES de recopilar datos sensibles
- ✅ Rechaza elegantemente casos que no cumplen regulación
- ✅ Escalación automática a compliance cuando hay alertas
- ✅ Audit trail completo de cada paso del onboarding

---

## Resumen de Valor Multi-Dominio

| Dominio | Problema Real | Solución con Decision Engine |
|---------|--------------|------------------------------|
| **Ventas** | Cross-sell sin contexto, pricing manual, ofertas inconsistentes | Reglas de elegibilidad + cálculos exactos + personalización por historial |
| **Servicio** | Escalación tardía, SLAs incumplidos, compensaciones incorrectas | Enrutamiento inteligente + validación de políticas + cálculo automático de créditos |
| **Retención** | Ofertas prematuras, descuentos sin validar rentabilidad, mismo approach para todos | Estrategia por motivo + validación de margen + cooldown de promociones |
| **Onboarding** | Pasos desordenados, validaciones omitidas, riesgo de compliance | Flujo obligatorio + screening automático + detección de alto riesgo |

El Decision Engine NO es sobre "fast path vs LLM". Es sobre:

1. **Determinismo donde se necesita**: matemáticas, validaciones, políticas
2. **Contexto entre interacciones**: historial, comportamiento previo
3. **Control de negocio**: cambiar reglas sin tocar código
4. **Compliance**: audit trail, consistencia, reglas no violables
5. **LLM acotado**: el LLM sigue ahí, pero con límites claros

¿Necesitas más ejemplos de algún dominio específico?
