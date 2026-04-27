# Decision Engine + LLM: Colaboración Real (Ejemplos Corregidos)

## Principio Fundamental

```
┌─────────────────┐
│ Decision Engine │ → Valida, Calcula, Decide QUÉ hacer
└────────┬────────┘
         │ (pasa datos + estrategia)
         ▼
┌─────────────────┐
│      LLM        │ → Conversa, Adapta, Decide CÓMO decirlo
└─────────────────┘
```

**Fast Path**: Solo turnos 100% robóticos (confirmaciones, lecturas de datos)
**LLM Acotado**: 80% de los casos - LLM conversa con restricciones claras
**LLM Libre**: 20% - conversaciones abiertas sin reglas específicas

---

## CASO 1: Promesa Rota (3ra vez) — LLM Acotado

### ❌ ANTES (mal ejemplo - Engine generaba todo):
```python
script_override = "Señor López, veo que esta es la tercera vez..."
# ← Engine generando conversación (MAL)
```

### ✅ AHORA (correcto - Engine decide, LLM conversa):

**1. Decision Engine analiza y decide:**
```python
ctx = SessionContext(
    customer_id="C78456",
    promesas_rotas_consecutivas=3,
    historial_promesas=[
        {"fecha": "2024-03-15", "excusa": "se_me_olvido"},
        {"fecha": "2024-03-22", "excusa": "se_me_olvido"},
        {"fecha": "2024-04-10", "excusa": None}
    ],
    intent="pide_tiempo",
    state="ESCUCHA_CLIENTE"
)

# Engine DECIDE qué hacer (no cómo decirlo)
result = engine.resolve(ctx)
# → {
#     action: "escalar_supervisor",
#     needs_llm: True,  # ← USA EL LLM
#     next_state: "CIERRE_ESCALADO",
#     
#     # Engine pasa DATOS al LLM:
#     variables: {
#         "promesas_rotas": 3,
#         "fechas_incumplidas": ["15 de marzo", "22 de marzo", "10 de abril"],
#         "patron_detectado": "misma_excusa_repetitiva",
#         "accion": "transferir_supervisor"
#     },
#     
#     # Engine pasa ESTRATEGIA al LLM:
#     strategy_prompt: """
#         SITUACIÓN: Cliente tiene 3 promesas incumplidas consecutivas 
#         ({{fechas_incumplidas}}). Patrón de mala fe detectado.
#         
#         ACCIÓN: Vas a transferirlo a supervisor.
#         
#         ESTRATEGIA DE CONVERSACIÓN:
#         
#         1. RECONOCE el patrón sin acusar directamente:
#            - Menciona las fechas: "veo que coordinamos pagos el [fechas]"
#            - Tono: profesional, no confrontacional
#            - NO uses palabras como "incumplió", "no pagó", "mintió"
#         
#         2. PRESENTA la escalación como AYUDA al cliente:
#            - "Por eso quiero conectarlo con un especialista..."
#            - "...que puede ofrecerle opciones más flexibles"
#            - Frame: es para beneficio del cliente, no castigo
#         
#         3. SI el cliente se molesta o pregunta por qué:
#            - Mantén calma y profesionalismo
#            - Reitera: "Es para asegurar que reciba la mejor atención"
#            - NO entres en discusión sobre promesas pasadas
#            - Ofrece transferir inmediatamente
#         
#         4. SI el cliente promete pagar HOY:
#            - Reconoce: "Aprecio su disposición..."
#            - Pero mantén la escalación: "...el especialista podrá 
#              ayudarle a formalizar eso mejor que yo"
#         
#         LÍMITES (no negociables):
#         - NO aceptes nueva promesa sin supervisor
#         - NO ofrezcas alternativas de pago tú mismo
#         - SÍ debes transferir, sin excepciones
#     """,
#     
#     escalation: {
#         "target": "SUPERVISOR_COBRANZA",
#         "priority": "HIGH",
#         "context": {...}
#     }
# }
```

**2. LLM recibe contexto y genera conversación natural:**
```
[LLM tiene: variables + strategy_prompt + historial de conversación]

Agente: "Señor López, veo que hemos coordinado pagos el 15 de marzo,
         el 22 de marzo, y el 10 de abril. Entiendo que han podido
         surgir imprevistos."
         
[LLM adapta según respuesta del cliente]

Cliente: "Es que tuve problemas con la app del banco"

Agente: "Comprendo la situación. Para que podamos encontrar la mejor
         solución, voy a conectarlo con un especialista que tiene más
         herramientas para casos como el suyo. Un momento por favor."

─────────────────────────────────────

[Variante: Si cliente se molesta]

Cliente: "¿Me están rechazando? ¡Ya les dije que voy a pagar!"

Agente: [LLM maneja emoción naturalmente]
        "Para nada, señor López. Aprecio mucho su disposición a pagar.
         Precisamente por eso quiero conectarlo con alguien que pueda
         ayudarle a formalizar ese compromiso de la mejor manera.
         Es para asegurar que reciba la atención que necesita."

Cliente: "Pero yo le puedo pagar a usted ahorita"

Agente: [LLM mantiene límite pero con empatía]
        "Se lo agradezco. El especialista podrá coordinar eso con usted
         mejor que yo, y además puede ofrecerle opciones adicionales.
         ¿Me permite transferirlo?"
```

**3. Escalación se ejecuta**

**¿Qué hizo cada uno?**
- ✅ Engine: Detectó patrón 3 promesas → decidió ESCALAR
- ✅ Engine: Pasó datos (fechas, patrón) y estrategia (cómo presentarlo)
- ✅ LLM: Generó conversación empática mencionando fechas
- ✅ LLM: Adaptó respuesta según reacción del cliente
- ✅ LLM: Mantuvo límite (no aceptar promesa) pero con tacto

---

## CASO 2: Crédito Personal — Monto Ajustado por Capacidad de Pago

### ✅ Colaboración correcta:

**1. Decision Engine valida y calcula:**
```python
ctx = SessionContext(
    monto_solicitado=50000,
    ingreso_mensual=8500,
    score_crediticio=680,
    creditos_actuales=[
        {"tipo": "auto", "cuota_mensual": 2800}
    ]
)

# Engine CALCULA (matemática exacta):
tasa_por_score = 0.18  # Score 680 → 18%
monto_max_por_score = 8500 * 5 = 42500  # 5x ingreso para score 680

# Validación de capacidad de pago:
cuota_nueva_solicitada = calcular_cuota(50000, 0.18/12, 36) = 1811
deuda_total = 2800 + 1811 = 4611
ratio_deuda_ingreso = 4611 / 8500 = 54%  # ❌ Excede límite 35%

# Calcular monto que SÍ puede pagar:
cuota_max_permitida = (8500 * 0.35) - 2800 = 175
monto_aprobable = calcular_monto_desde_cuota(175, 0.18/12, 36) = 4830

# Engine DECIDE:
result = engine.resolve(ctx)
# → {
#     action: "ofrecer_monto_ajustado",
#     needs_llm: True,  # ← LLM conversará
#     next_state: "OFERTA_AJUSTADA",
#     
#     # DATOS para el LLM:
#     variables: {
#         "monto_solicitado": 50000,
#         "monto_aprobable": 4830,
#         "diferencia": 45170,
#         "cuota_mensual": 175,
#         "tasa_anual": 18.0,
#         "plazo_meses": 36,
#         "razon_ajuste": "capacidad_pago_insuficiente",
#         
#         # Datos para explicación:
#         "ingreso_mensual": 8500,
#         "deuda_actual": 2800,
#         "ratio_deuda_actual": "54%",
#         "ratio_deuda_limite": "35%",
#         
#         # Alternativas:
#         "alternativa_1": "liquidar_parte_auto_12_meses",
#         "alternativa_2": "co_deudor_ingreso_adicional"
#     },
#     
#     # ESTRATEGIA para el LLM:
#     strategy_prompt: """
#         SITUACIÓN: Cliente solicitó Q.50,000 pero capacidad de pago
#         solo permite Q.4,830.
#         
#         ESTRATEGIA: Presenta el monto aprobable como BUENA NOTICIA,
#         no como rechazo.
#         
#         1. INICIA POSITIVO:
#            - "Tengo buenas noticias sobre su solicitud..."
#            - "Su perfil fue pre-aprobado por Q.{{monto_aprobable}}"
#            - Frame: es una APROBACIÓN, no un rechazo
#         
#         2. EXPLICA LA DIFERENCIA (solo si cliente pregunta):
#            - Razón: capacidad de pago actual vs compromisos existentes
#            - Usa datos: "ingreso Q.{{ingreso_mensual}}, compromiso
#              auto Q.{{deuda_actual}}"
#            - Tono: técnico pero comprensible, no condescendiente
#         
#         3. OFRECE ALTERNATIVAS CONSTRUCTIVAS:
#            a) Proceder con Q.{{monto_aprobable}} ahora
#            b) En 12 meses, cuando liquide más del auto, solicitar más
#            c) Agregar co-deudor con ingresos adicionales
#         
#         4. SI cliente insiste en Q.50,000:
#            - Valida su necesidad: "Entiendo que necesita esa cantidad..."
#            - Explica restricción: política de riesgo del banco
#            - Redirige a alternativas: "Veamos cuál le funciona mejor..."
#         
#         5. SI cliente pregunta "¿por qué tan poco?":
#            - NO te pongas a la defensiva
#            - Explica: consideramos ingreso, deudas actuales, y límites
#              de endeudamiento saludable
#            - Enfatiza: "Es para proteger su salud financiera"
#         
#         TONO: Profesional, consultivo, orientado a soluciones
#         EVITA: Palabras como "lástima", "desafortunadamente", "no califica"
#     """
# }
```

**2. LLM genera conversación adaptativa:**
```
Agente: "Juan, tengo buenas noticias sobre su solicitud.
         Su perfil fue pre-aprobado por Q.4,830 en 36 meses,
         con una cuota mensual de Q.175 y tasa del 18% anual."

[LLM espera reacción - puede ir por varios caminos]

─────────────────────────────────────
CAMINO A: Cliente acepta sin preguntar

Cliente: "Ok, ¿qué sigue?"

Agente: [LLM procede con siguiente paso]
        "Perfecto. Para finalizar solo necesito confirmar en qué
         cuenta bancaria desea recibir el desembolso..."

─────────────────────────────────────
CAMINO B: Cliente pregunta por diferencia

Cliente: "¿Por qué solo Q.4,830? Yo pedí Q.50,000"

Agente: [LLM explica con datos que el Engine le dio]
        "Entiendo. El monto se calcula considerando su ingreso mensual
         de Q.8,500 y su compromiso actual del crédito de auto por Q.2,800.
         
         Para mantener un endeudamiento saludable, trabajamos con un máximo
         del 35% de su ingreso destinado a deudas. Con el auto y el nuevo
         crédito, eso nos da Q.4,830 como monto aprobable.
         
         Lo positivo es que tenemos dos alternativas..."

Cliente: "¿Y si liquido el auto primero?"

Agente: [LLM improvisa con info que tiene]
        "Exacto, esa es una de las opciones. Si en 12 meses liquida
         una parte mayor del auto, su capacidad aumenta y puede solicitar
         un monto mayor. ¿Le gustaría proceder con Q.4,830 ahora, o
         prefiere esperar a mejorar esa capacidad?"

─────────────────────────────────────
CAMINO C: Cliente se frustra

Cliente: "Esto es ridículo. ¡Necesito Q.50,000 para mi negocio!"

Agente: [LLM maneja emoción sin ponerse defensivo]
        "Comprendo perfectamente que necesita esa cantidad para su negocio.
         
         El monto se basa en políticas de riesgo del banco que consideran
         su capacidad de pago. No es algo personal.
         
         Si necesita Q.50,000, podemos explorar opciones como agregar un
         co-deudor con ingresos adicionales, o considerar un crédito
         específico para negocio que tiene otros requisitos. ¿Le gustaría
         que revisemos esas alternativas?"
```

**¿Qué hizo cada uno?**
- ✅ Engine: Calculó cuota con fórmula financiera exacta
- ✅ Engine: Validó capacidad de pago (ratio 54% > 35%)
- ✅ Engine: Determinó monto aprobable (Q.4,830)
- ✅ Engine: Identificó alternativas viables
- ✅ LLM: Presentó como buena noticia (no rechazo)
- ✅ LLM: Adaptó explicación según preguntara o no
- ✅ LLM: Manejó frustración con empatía
- ✅ LLM: Improvisó respuestas a preguntas no previstas

---

## CASO 3: Tarjeta Ficohsa — Recomendación por Elegibilidad

### ✅ Colaboración correcta:

**1. Decision Engine valida elegibilidad:**
```python
ctx = SessionContext(
    spending_habits="restaurantes_gasolina",
    ingreso_mensual=4000,
    tiene_otras_tarjetas=True,
    cantidad_tarjetas_actuales=2
)

# Engine VALIDA contra matriz de productos:
matriz_elegibilidad = {
    "CashBack": {
        "ingreso_min": 5000,  # ❌ Cliente tiene 4000
        "score_min": 650,
        "max_tarjetas_existentes": 3
    },
    "CashBack_Gasolina": {
        "ingreso_min": 5000,  # ❌ Cliente tiene 4000
        "score_min": 650
    },
    "La_Torre": {
        "ingreso_min": 4000,  # ✅ Cliente califica
        "score_min": 620
    }
}

# Engine DECIDE:
tarjetas_elegibles = ["La_Torre"]  # Solo esta califica

result = engine.resolve(ctx)
# → {
#     action: "recomendar_tarjeta_elegible",
#     needs_llm: True,  # ← LLM presentará
#     next_state: "RECOMENDAR_TARJETA",
#     
#     # DATOS para el LLM:
#     variables: {
#         "tarjeta_recomendada": "La_Torre",
#         "beneficio_principal": "10% en Supermercado La Torre",
#         "beneficio_secundario": "puntos en todos los comercios",
#         "primer_año": "gratis",
#         "spending_cliente": "restaurantes_gasolina",
#         
#         # Info que el LLM NO debe mencionar:
#         "tarjetas_no_elegibles": ["CashBack", "CashBack_Gasolina"],
#         "razon_no_elegible": "ingreso_insuficiente"
#     },
#     
#     # ESTRATEGIA para el LLM:
#     strategy_prompt: """
#         SITUACIÓN: Cliente gasta en restaurantes + gasolina.
#         Ingreso Q.4,000 → solo califica para La Torre.
#         
#         ESTRATEGIA: Presenta La Torre como LA MEJOR para su perfil.
#         NO menciones que NO califica para otras.
#         
#         1. PRESENTA La Torre como ideal para su perfil:
#            - Conecta con sus hábitos: "como usted gasta en [spending]"
#            - Beneficio clave: 10% en La Torre (muy atractivo)
#            - Beneficio adicional: también da puntos en restaurantes/gasolina
#            - Primer año gratis
#         
#         2. SI cliente pregunta específicamente por CashBack:
#            - NO digas "no califica" o "ingreso insuficiente"
#            - Redirige sutilmente: "La Torre le da más beneficio según
#              su perfil de consumo"
#            - Enfatiza ventaja: "10% en supermercado vs 3% que da CashBack"
#            - Si insiste: "CashBack es más orientada a perfiles con
#              gastos muy altos en restaurantes. Para su caso, La Torre
#              le conviene más"
#         
#         3. SI cliente pregunta "¿puedo aplicar a ambas?":
#            - "Por su perfil, le recomiendo empezar con La Torre"
#            - "Una vez tenga historial con nosotros, puede solicitar otras"
#            - Frame: es estrategia, no restricción
#         
#         4. CIERRA enfocando en beneficios:
#            - "¿Le gustaría que procedamos con La Torre?"
#            - NO des opciones de tarjetas que no califican
#         
#         TONO: Entusiasta, consultivo
#         EVITA: "No califica", "no puede", "requisitos insuficientes"
#     """
# }
```

**2. LLM conversa adaptándose a reacciones:**
```
Agente: "Basándome en que usted gasta en restaurantes y gasolina,
         la tarjeta ideal para su perfil es La Torre.
         
         Le da un 10% de descuento en todos los supermercados La Torre
         y sus tiendas. Además, acumula puntos en todos los demás comercios,
         incluyendo restaurantes y gasolineras donde usted gasta.
         
         Primer año completamente gratis. ¿Qué le parece?"

[LLM adapta según respuesta]

─────────────────────────────────────
RESPUESTA A: Cliente acepta

Cliente: "Suena bien, ¿cómo procedo?"

Agente: [LLM continúa con solicitud]
        "Perfecto. Para su solicitud necesito confirmarme..."

─────────────────────────────────────
RESPUESTA B: Cliente pregunta por otra

Cliente: "¿Y la CashBack que dan 7% en restaurantes?"

Agente: [LLM redirige SIN mencionar "no califica"]
        "CashBack es una excelente tarjeta también. La diferencia es
         que La Torre le da MÁS descuento en supermercados (10% vs 3%)
         y para su perfil de consumo, termina beneficiándose más.
         
         ¿Quiere que le calcule cuánto ahorraría con cada una según
         su gasto promedio mensual?"

Cliente: "Dale, calcúlame"

Agente: [LLM improvisa con lógica]
        "Si gasta, digamos, Q.2,000 mensuales en supermercados,
         con La Torre ahorra Q.200. Con CashBack serían Q.60.
         
         En restaurantes, si gasta Q.1,000, con CashBack ahorra Q.70,
         con La Torre acumula puntos equivalentes a unos Q.30.
         
         Total: La Torre Q.230 vs CashBack Q.130 al mes.
         La Torre le conviene más. ¿Procedemos con esa?"

─────────────────────────────────────
RESPUESTA C: Cliente insiste en CashBack

Cliente: "Pero yo quiero la CashBack porque voy mucho a restaurantes"

Agente: [LLM mantiene límite pero con tacto]
        "Entiendo que los restaurantes son importantes para usted.
         
         CashBack está más orientada a perfiles con gastos muy altos
         en restaurantes. Para asegurar que reciba la mejor tarjeta
         desde el inicio, le recomiendo La Torre.
         
         Una vez tenga historial con nosotros y veamos su comportamiento
         de consumo, puede solicitar CashBack como segunda tarjeta.
         
         ¿Le parece bien empezar con La Torre?"
```

**¿Qué hizo cada uno?**
- ✅ Engine: Validó ingreso contra requisitos de cada tarjeta
- ✅ Engine: Determinó que solo La Torre es viable
- ✅ Engine: Dio estrategia de NO mencionar "no califica"
- ✅ LLM: Presentó La Torre de forma atractiva
- ✅ LLM: Improvisó cálculo de ahorro cuando cliente preguntó
- ✅ LLM: Redirigió consulta sobre CashBack sin decir "no califica"
- ✅ LLM: Manejó insistencia con alternativa futura

---

## CASO 4: "Ya Pagué" sin Comprobante (2da vez)

### ✅ Colaboración correcta:

**1. Decision Engine detecta patrón:**
```python
ctx = SessionContext(
    historial_ya_pago_sin_comprobante=[
        {"fecha": "2024-03-20", "verificado": False, "pago_real": False}
    ],
    intent="ya_pago",
    outstanding_balance=2200
)

# Engine DETECTA: 2da vez que dice "ya pagué" sin comprobante
veces_sin_comprobante = len(ctx.historial_ya_pago_sin_comprobante)  # 1

result = engine.resolve(ctx)
# → {
#     action: "exigir_comprobante_firme",
#     needs_llm: True,  # ← LLM conversará
#     next_state: "REQUERIR_COMPROBANTE",
#     
#     # DATOS:
#     variables: {
#         "saldo_pendiente": 2200,
#         "comprobante_obligatorio": True,
#         "historial_ya_pago_falso": 1,
#         "seguimiento_24h": True
#     },
#     
#     # ESTRATEGIA:
#     strategy_prompt: """
#         SITUACIÓN: Cliente dice "ya pagué" pero hace 1 mes dijo lo mismo
#         y no había pago real. Saldo sigue pendiente: Q.2,200.
#         
#         ESTRATEGIA: Pedir comprobante con firmeza pero sin acusar.
#         
#         1. RECONOCE que dice que pagó:
#            - "Me alegra escuchar eso..."
#            - Tono: neutral, profesional
#         
#         2. SOLICITA comprobante de forma clara:
#            - "Para dar seguimiento NECESITO el número de comprobante"
#            - NO es opcional - usa "necesito", no "me podría"
#            - Explica para qué: "así actualizo en sistema inmediatamente"
#         
#         3. SI dice "no lo tengo a la mano":
#            - Ofrece ESPERAR: "Puedo esperar mientras lo busca"
#            - Pregunta dónde pagó: "¿En qué banco o medio lo hizo?"
#            - Guíalo: "Puede revisarlo en su correo o app del banco"
#            - LÍMITE: espera máximo 2 minutos
#         
#         4. SI después de 2 min no lo tiene:
#            - "Sin el comprobante no puedo verificar el pago"
#            - "Si no se refleja en sistema, el saldo sigue pendiente"
#            - Pregunta directa: "¿Está seguro de haber realizado el pago?"
#            - Ofrece: "Le llamo mañana para que me lo comparta"
#         
#         5. SI dice "lo tengo en casa / no sé dónde está":
#            - Programa seguimiento: "Le anoto que mencionó haber pagado"
#            - "Le contacto mañana para el comprobante"
#            - Advierte: "Si no aparece en sistema, le estaré llamando"
#         
#         TONO: Firme pero respetuoso. NO acusatorio.
#         LÍMITE NO NEGOCIABLE: NO cierres sin comprobante.
#     """
# }
```

**2. LLM ejecuta con adaptación en tiempo real:**
```
Agente: "Me alegra que pudo realizarlo, señor Martínez.
         Para actualizarlo en nuestro sistema, necesito que me
         proporcione el número de comprobante de su pago."

[LLM espera y adapta]

─────────────────────────────────────
ESCENARIO A: Cliente da comprobante

Cliente: "Es el 789456123"

Agente: [LLM valida formato y continúa]
        "Perfecto, número 789456123. Ya lo tengo anotado.
         Voy a verificarlo en sistema y le confirmo por mensaje
         una vez se refleje. Muchas gracias por su pago."

─────────────────────────────────────
ESCENARIO B: Cliente dice que no lo tiene

Cliente: "No lo tengo ahorita a la mano"

Agente: [LLM ofrece esperar, mantiene firmeza]
        "No hay problema. ¿En qué banco o medio realizó el pago?
         Puedo esperar mientras lo busca en su correo electrónico
         o en la app de su banco."

Cliente: "Es que estoy en la calle"

Agente: [LLM mantiene límite pero ofrece alternativa]
        "Entiendo. Lo que voy a hacer es dejarle anotado que
         me indicó que realizó el pago. Le estaré llamando
         mañana para que me comparta el comprobante.
         
         Es importante que lo tenga listo, porque si el pago
         no aparece en nuestro sistema en las próximas horas,
         el saldo sigue pendiente. ¿Le parece bien que le
         contacte mañana?"

─────────────────────────────────────
ESCENARIO C: Cliente evade / se molesta

Cliente: "Ya le dije que pagué, ¿no me cree?"

Agente: [LLM maneja emoción sin acusar]
        "Le creo, señor Martínez. El comprobante es solo para
         fines administrativos. Todos los pagos necesitan
         verificación en sistema.
         
         Sin el número no puedo dar seguimiento. ¿Puede buscarlo
         y me devuelve la llamada? O yo le llamo mañana si
         prefiere. Pero sí es necesario tenerlo."

Cliente: "Bueno, búsquelo usted en su sistema"

Agente: [LLM explica pacientemente]
        "Con gusto lo verifico, pero para eso necesito el número
         de comprobante o al menos la fecha exacta y el banco.
         ¿Me puede decir cuándo lo hizo y por qué medio?"

[Cliente da info vaga o no responde]

Agente: [LLM cierra con seguimiento claro]
        "Señor Martínez, voy a dejar anotado que usted mencionó
         haber pagado. Le contacto mañana para el comprobante.
         Si el pago no se refleja, el saldo de Q.2,200 sigue
         vigente. Cualquier duda, quedo a sus órdenes."
```

**¿Qué hizo cada uno?**
- ✅ Engine: Detectó historial de "ya pagué" falso previo
- ✅ Engine: Decidió exigir comprobante (no opcional)
- ✅ Engine: Dio límites claros (esperar max 2 min)
- ✅ LLM: Manejó cada respuesta del cliente naturalmente
- ✅ LLM: Ofreció esperar, guiar, programar seguimiento
- ✅ LLM: Mantuvo límite sin cerrar sin comprobante
- ✅ LLM: Gestionó molestia del cliente con paciencia

---

## Resumen: Cuando usar cada modo

### **Fast Path (sin LLM): ~15% de turnos**
Solo turnos 100% robóticos donde NO hay conversación real:
```python
# Ejemplo: Confirmar datos leídos
result = {
    "script_override": "Perfecto, su solicitud queda registrada con número 789456.",
    "needs_llm": False
}
# TTS reproduce directo
```

### **LLM Acotado (con strategy_prompt): ~80% de turnos**
Conversación natural pero con restricciones de negocio:
```python
# Ejemplo: Todos los casos anteriores
result = {
    "needs_llm": True,
    "variables": {...},  # Datos exactos
    "strategy_prompt": "..."  # Límites y estrategia
}
# LLM conversa dentro de límites
```

### **LLM Libre (sin restricciones): ~5% de turnos**
Conversación totalmente abierta:
```python
# Ejemplo: Cliente cuenta historia personal compleja
# No hay regla de negocio aplicable
# LLM maneja completamente con empatía
```

---

## La Colaboración en Una Imagen

```
┌─────────────────────────────────────────────────────────┐
│               TURNO CONVERSACIONAL                       │
│                                                          │
│  Cliente: "Necesito Q.50,000 para mi negocio"           │
└────────────────────┬────────────────────────────────────┘
                     │
                     ▼
         ┌───────────────────────┐
         │   DECISION ENGINE     │
         │                       │
         │  • Valida score       │
         │  • Calcula cuota      │
         │  • Verifica capacidad │
         │  • DECIDE: Q.4,830    │
         └───────────┬───────────┘
                     │
                     │ Pasa datos + estrategia
                     │
                     ▼
         ┌───────────────────────┐
         │        LLM            │
         │                       │
         │  • Recibe: Q.4,830    │
         │  • Recibe: estrategia │
         │  • GENERA conversación│
         │  • ADAPTA según cliente│
         └───────────┬───────────┘
                     │
                     ▼
         ┌───────────────────────┐
         │   CONVERSACIÓN        │
         │                       │
         │ "Juan, tengo buenas   │
         │  noticias, su perfil  │
         │  fue pre-aprobado..." │
         │                       │
         │ [adapta según responda]│
         └───────────────────────┘
```

**Engine = Cerebro de reglas de negocio**
**LLM = Cerebro conversacional empático**

¿Ahora sí queda claro que son **colaboradores**, no sustitutos?
