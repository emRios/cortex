"""Léxicos semilla del clasificador lite.

Las frases base provienen de los `system_prompt_modifier` de los YAML de
campaña de opción cerrada (p. ej. `test_admosa_repuestos_encuesta_v1.yaml`).
No es un modelo entrenado: es un diccionario auditable y editable por campaña.

Todo término se compara ya normalizado (minúsculas, sin acentos, sin
puntuación) — ver `classifier.normalize`.
"""
from __future__ import annotations

# --- Afirmación / negación genéricas (compartidas por varios arquetipos) ---
AFIRMA = [
    "si", "sii", "sip", "claro", "correcto", "exacto", "exacta", "cabal",
    "asi es", "aja", "ok", "okay", "dale", "va", "esta bien", "de acuerdo",
    "confirmo", "afirmativo", "por supuesto", "efectivamente", "seguro",
    "hagamoslo", "proceda", "esta correcto", "muy bien",
]

NIEGA = [
    "no", "nop", "nope", "nunca", "jamas", "negativo",
]

# --- IDENTIDAD (SALUDO / ACLARACION_SALUDO) ---
# Fix 2b: un saludo CON enganche ("aló, buenas tardes", "hola, cuénteme") sí
# cuenta como confirmación — el dato real ADMOSA lo confirma, aunque la tabla
# resumen los marcara ambiguos. Por eso los saludos van aquí.
IDENT_CONFIRMA = AFIRMA + [
    "soy yo", "soy", "con el habla", "con ella habla", "el habla", "ella habla",
    "le escucho", "escucho", "digame", "cuenteme", "cuentame", "adelante",
    "a la orden", "yo le atiendo", "atiendo", "habla", "aca es", "aqui es",
    "alo", "hola", "buenas", "buenos dias", "buenas tardes", "buenas noches",
]
IDENT_NIEGA = [
    "equivocado", "no lo conozco", "no soy", "no vive", "no es esa",
    "no es el", "no esta", "nadie", "numero equivocado", "no corresponde",
    "no soy yo", "aqui no vive", "desconocido",
]

# --- ACEPTACION (MOTIVO_LLAMADA / ACLARACION_MOTIVO) ---
ACEPTA = AFIRMA + [
    "le escucho", "digame", "cuenteme", "cuentame", "a la orden",
    "claro que si", "no hay problema",
]
RECHAZA = [
    "no puedo", "estoy ocupado", "estoy ocupada", "ocupado", "ocupada",
    "no tengo tiempo", "no me interesa", "no necesito", "no deseo", "no quiero",
    "no gracias", "mejor no", "ahora no", "otro momento",
]

# --- SI/NO (P6, P9) ---
SINO_SI = AFIRMA + ["asi es"]
SINO_NO = ["no", "aun no", "todavia no", "no me", "esta mal", "no es",
           "no corresponde", "incorrecto", "revise", "reviselo"]

# --- ESCALA 1-5 (P1-P5, P7, P8). Orden: específicos antes que genéricos. ---
# El valor es el label enum tal cual lo espera el YAML (`extracted`).
ESCALA = [
    ("Muy malo", ["muy malo", "muy mala", "pesimo", "pesima", "terrible", "horrible"]),
    ("Muy bueno", ["muy bueno", "muy buena", "excelente", "genial", "muy bien",
                   "buenisimo", "perfecto"]),
    ("Regular", ["regular", "mas o menos", "normal", "ahi va", "ni bien ni mal",
                 "ni fu ni fa"]),
    ("Bueno", ["bueno", "buena", "bien", "aceptable"]),
    ("Malo", ["malo", "mala", "deficiente", "mal"]),
]
# Polaridad de cada nivel para mapear a transición respuesta_positiva/negativa.
ESCALA_POSITIVA = {"Muy bueno", "Bueno"}
ESCALA_NEGATIVA = {"Regular", "Malo", "Muy malo"}

# --- CONFORMIDAD (P9 costo/factura en taller: conforme/no_conforme) ---
# Polaridad + léxico de precio. La disconformidad (negación/queja de precio)
# domina, igual que en sino.
NO_CONFORME = [
    "no conforme", "no estoy de acuerdo", "no de acuerdo", "no me parece",
    "alto", "elevado", "caro", "carisimo", "excesivo", "muy caro",
    "un poco alto", "algo alto", "algo elevado", "inconveniente",
    "malo", "mala", "mucho", "demasiado",
]
CONFORME = AFIRMA + [
    "conforme", "de acuerdo", "justo", "razonable", "me parece bien",
    "todo bien", "accesible", "barato", "economico",
]

# --- COMENTARIO (COMENTARIOS_FINALES_*) ---
# Fix 2c: marcadores FUERTES de "sin comentario" — válidos aunque la frase sea
# larga ("...ninguna sugerencia nada más").
NO_COMENTARIO_FUERTE = [
    "ninguna", "ninguno", "ningun", "nada mas", "nada que", "ninguna sugerencia",
    "ninguna queja", "ningun comentario", "no tengo comentarios", "no tengo nada",
    "por el momento no", "de momento no",
]
# Marcadores débiles: solo cuentan en respuestas cortas (evita falsos positivos
# con quejas que contienen "no"/"nada" incidental).
SIN_COMENTARIO = [
    "no", "nada", "todo bien", "asi esta bien", "no gracias", "esta bien asi",
]
