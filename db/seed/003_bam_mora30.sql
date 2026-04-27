-- ============================================================
-- Seed v2: BAM Mora 30 — Alineado con bam_mora30_decision_engine.yaml
-- Las reglas manejan las transiciones @decision_engine del YAML
-- ============================================================

-- Producto
INSERT INTO products (product_code, name, max_plan_months, min_payment_pct, interest_rate, allows_discount, max_discount_pct) VALUES
('TC-BAM-CLASICA', 'Tarjeta BAM Clásica', 6, 10.00, 4.50, FALSE, 0),
('TC-BAM-GOLD',    'Tarjeta BAM Gold',     9, 5.00,  3.80, FALSE, 0),
('TC-BAM-PLAT',    'Tarjeta BAM Platinum', 12, 5.00,  2.80, TRUE, 10.00);

-- Campaña
INSERT INTO campaigns (campaign_id, name, channel) VALUES
('bam_mora30', 'BAM Mora 30 - Primer Contacto', 'voice');


-- ═══════════════════════════════════════════════════════════════
-- ESCUCHA_CLIENTE: transiciones @decision_engine
-- ═══════════════════════════════════════════════════════════════

-- acepta_pagar → Engine decide si pago total o asegurar fecha
INSERT INTO decision_rules (rule_id, campaign_id, state, intent, conditions, action, action_params, next_state, needs_llm, priority) VALUES
('bam30__escucha__acepta_pagar_low', 'bam_mora30', 'ESCUCHA_CLIENTE', 'acepta_pagar',
 '{"days_past_due": {"op": "<=", "value": 15}}',
 'go_to_payment', '{}', 'PAGO_TOTAL', FALSE, 20),

('bam30__escucha__acepta_pagar_mid', 'bam_mora30', 'ESCUCHA_CLIENTE', 'acepta_pagar',
 '{"days_past_due": {"op": ">", "value": 15}}',
 'go_to_payment', '{}', 'ASEGURAR_FECHA_HORA', FALSE, 10);

INSERT INTO response_templates (rule_id, template_text, variant) VALUES
('bam30__escucha__acepta_pagar_low', 'Me alegra escuchar eso. Su saldo pendiente es de {amount_due} quetzales. ¿Puede realizarlo hoy o mañana antes de medio día?', 1),
('bam30__escucha__acepta_pagar_low', 'Qué bueno. Fíjese que el monto pendiente son {amount_due} quetzales. ¿Lo podemos contar para hoy?', 2),
('bam30__escucha__acepta_pagar_mid', 'Perfecto. ¿Me confirma qué día y a qué hora haría su pago? Tiene BAM Net, Link de pago, agencias BAM o Pronet.', 1),
('bam30__escucha__acepta_pagar_mid', 'Muy bien. ¿Cuándo podría realizarlo? Puede ser por BAM Net, agencia, o Pronet.', 2);

-- tiene_dificultad → Engine decide si sondear RDM o ir directo a mínimo
INSERT INTO decision_rules (rule_id, campaign_id, state, intent, conditions, action, action_params, next_state, needs_llm, strategy_prompt, priority) VALUES
('bam30__escucha__dificultad_new', 'bam_mora30', 'ESCUCHA_CLIENTE', 'tiene_dificultad',
 '{"previous_attempts": {"op": "==", "value": 0}}',
 'sondear_rdm', '{}', 'SOLICITAR_RDM', FALSE, NULL, 20),

('bam30__escucha__dificultad_repeat', 'bam_mora30', 'ESCUCHA_CLIENTE', 'tiene_dificultad',
 '{"previous_attempts": {"op": ">", "value": 0}}',
 'offer_minimum', '{}', 'PAGO_MINIMO', FALSE, NULL, 10);

INSERT INTO response_templates (rule_id, template_text, variant) VALUES
('bam30__escucha__dificultad_new', 'Entiendo. Para poder ayudarle mejor, ¿podría contarme si ha tenido alguna reducción de ingresos o algún gasto imprevisto?', 1),
('bam30__escucha__dificultad_new', 'Comprendo. Fíjese que quiero encontrar la mejor opción para usted. ¿Me puede contar qué pasó?', 2),
('bam30__escucha__dificultad_repeat', 'Mire, su pago mínimo es de {minimum_payment} quetzales. ¿Podría contar con ese pago hoy o mañana?', 1),
('bam30__escucha__dificultad_repeat', 'Entiendo. Lo que podemos hacer es que cubra el mínimo de {minimum_payment} quetzales. ¿Le es posible?', 2);

-- rechaza → Engine decide estrategia según perfil
INSERT INTO decision_rules (rule_id, campaign_id, state, intent, conditions, action, action_params, next_state, needs_llm, strategy_prompt, priority) VALUES
('bam30__escucha__rechaza_seg_ab', 'bam_mora30', 'ESCUCHA_CLIENTE', 'rechaza',
 '{"segment": {"op": "in", "value": ["A", "B"]}}',
 'retention_pitch', '{}', 'NEGOCIACION_OBJECIONES', TRUE,
 'Cliente segmento premium rechaza. Usa tono empático. Menciona que su buen historial crediticio está en juego. Ofrece escuchar su situación antes de hablar de montos. NO presiones. Máximo 2 oraciones.',
 20),

('bam30__escucha__rechaza_seg_cd', 'bam_mora30', 'ESCUCHA_CLIENTE', 'rechaza',
 '{"segment": {"op": "in", "value": ["C", "D"]}}',
 'soft_close_attempt', '{}', 'NEGOCIACION_OBJECIONES', TRUE,
 'Cliente rechaza. Sé breve y directo. Menciona que el pago mínimo es de {minimum_payment} quetzales. Si insiste en no pagar, respeta su decisión y cierra cordialmente. Máximo 2 oraciones.',
 10);

-- pide_tiempo → Engine decide según días de mora
INSERT INTO decision_rules (rule_id, campaign_id, state, intent, conditions, action, action_params, next_state, needs_llm, priority) VALUES
('bam30__escucha__tiempo_ok', 'bam_mora30', 'ESCUCHA_CLIENTE', 'pide_tiempo',
 '{"days_past_due": {"op": "<=", "value": 10}}',
 'grant_time', '{}', 'ASEGURAR_FECHA_HORA', FALSE, 20),

('bam30__escucha__tiempo_push', 'bam_mora30', 'ESCUCHA_CLIENTE', 'pide_tiempo',
 '{"days_past_due": {"op": ">", "value": 10}}',
 'push_for_date', '{}', 'ASEGURAR_FECHA_HORA', FALSE, 10);

INSERT INTO response_templates (rule_id, template_text, variant) VALUES
('bam30__escucha__tiempo_ok', 'Claro, entiendo. ¿Me puede confirmar una fecha y hora para su pago? Así le damos seguimiento.', 1),
('bam30__escucha__tiempo_push', 'Mire, fíjese que ya lleva {days_past_due} días y es importante regularizar pronto. ¿Qué día podemos contar con su pago?', 1),
('bam30__escucha__tiempo_push', 'Entiendo, pero le comento que entre más pronto regularice, menos intereses se generan. ¿Puede ser esta semana?', 2);


-- ═══════════════════════════════════════════════════════════════
-- SOLICITAR_RDM: transiciones @decision_engine
-- ═══════════════════════════════════════════════════════════════

INSERT INTO decision_rules (rule_id, campaign_id, state, intent, conditions, action, action_params, next_state, needs_llm, strategy_prompt, priority) VALUES
('bam30__rdm__explica_salud', 'bam_mora30', 'SOLICITAR_RDM', 'explica_situacion',
 '{}',
 'empathetic_offer', '{}', 'PAGO_MINIMO', TRUE,
 'El cliente explicó una dificultad. Muestra empatía genuina. Reconoce su situación. Luego ofrece el pago mínimo de {minimum_payment} quetzales como algo manejable. Usa "fíjese que" y "lo que podemos hacer es". Máximo 3 oraciones.',
 10),

('bam30__rdm__no_explica', 'bam_mora30', 'SOLICITAR_RDM', 'no_quiere_explicar',
 '{}',
 'direct_offer', '{}', 'PAGO_MINIMO', FALSE, NULL, 10);

INSERT INTO response_templates (rule_id, template_text, variant) VALUES
('bam30__rdm__no_explica', 'No hay problema. Mire, su pago mínimo es de {minimum_payment} quetzales. ¿Podría contar con ese pago hoy o mañana?', 1),
('bam30__rdm__no_explica', 'Está bien, no se preocupe. Lo que le puedo ofrecer es cubrir el mínimo de {minimum_payment} quetzales. ¿Le funciona?', 2);


-- ═══════════════════════════════════════════════════════════════
-- PAGO_TOTAL: transiciones @decision_engine
-- ═══════════════════════════════════════════════════════════════

INSERT INTO decision_rules (rule_id, campaign_id, state, intent, conditions, action, action_params, next_state, needs_llm, priority) VALUES
('bam30__total__no_puede', 'bam_mora30', 'PAGO_TOTAL', 'no_puede_total',
 '{}',
 'offer_minimum', '{}', 'PAGO_MINIMO', FALSE, 10),

('bam30__total__rechaza', 'bam_mora30', 'PAGO_TOTAL', 'rechaza',
 '{}',
 'handle_objection', '{}', 'NEGOCIACION_OBJECIONES', FALSE, 10),

('bam30__total__tiempo', 'bam_mora30', 'PAGO_TOTAL', 'pide_tiempo',
 '{}',
 'push_for_date', '{}', 'ASEGURAR_FECHA_HORA', FALSE, 10);

INSERT INTO response_templates (rule_id, template_text, variant) VALUES
('bam30__total__no_puede', 'Entiendo. Mire, su pago mínimo es de {minimum_payment} quetzales. ¿Podría contar con ese pago hoy o mañana antes de medio día?', 1),
('bam30__total__no_puede', 'Comprendo. Lo que podemos hacer es cubrir el mínimo de {minimum_payment} quetzales para mantener su cuenta al corriente. ¿Le es posible?', 2),
('bam30__total__rechaza', 'Entiendo su situación. Mire, lo que queremos es ayudarle a que su récord crediticio no se vea afectado. ¿Qué le parece si vemos una opción que se ajuste?', 1),
('bam30__total__tiempo', 'Mire, entre más pronto regularice, menos intereses se generan. ¿Qué día podemos contar con su pago?', 1);


-- ═══════════════════════════════════════════════════════════════
-- PAGO_MINIMO: transiciones @decision_engine
-- ═══════════════════════════════════════════════════════════════

INSERT INTO decision_rules (rule_id, campaign_id, state, intent, conditions, action, action_params, next_state, needs_llm, strategy_prompt, priority) VALUES
('bam30__minimo__no_puede', 'bam_mora30', 'PAGO_MINIMO', 'no_puede_minimo',
 '{"days_past_due": {"op": "<=", "value": 20}}',
 'offer_fraction', '{}', 'NEGOCIACION_FRACCIONAMIENTO', FALSE, NULL, 20),

('bam30__minimo__no_puede_late', 'bam_mora30', 'PAGO_MINIMO', 'no_puede_minimo',
 '{"days_past_due": {"op": ">", "value": 20}}',
 'last_attempt', '{}', 'NEGOCIACION_FRACCIONAMIENTO', TRUE,
 'Cliente no puede pagar ni el mínimo y tiene más de 20 días de mora. Sé empático pero firme. Ofrece fraccionamiento como última alternativa. Menciona que esto evitaría reportes a buró. Máximo 2 oraciones.',
 10),

('bam30__minimo__rechaza', 'bam_mora30', 'PAGO_MINIMO', 'rechaza',
 '{}',
 'handle_objection', '{}', 'NEGOCIACION_OBJECIONES', FALSE, NULL, 10),

('bam30__minimo__tiempo', 'bam_mora30', 'PAGO_MINIMO', 'pide_tiempo',
 '{}',
 'push_for_date', '{}', 'ASEGURAR_FECHA_HORA', FALSE, NULL, 10);

INSERT INTO response_templates (rule_id, template_text, variant) VALUES
('bam30__minimo__no_puede', 'Lo que podemos hacer es fraccionar el pago en cuotas para que sea más cómodo. ¿Qué monto podría abonar en los próximos días?', 1),
('bam30__minimo__no_puede', 'Entiendo. Fíjese que podemos dividir el pago en partes. ¿Cuánto podría dar como primer abono?', 2),
('bam30__minimo__rechaza', 'Entiendo. Mire, lo importante es encontrar una solución que le funcione. ¿Me permite comentarle una alternativa?', 1),
('bam30__minimo__tiempo', '¿Me confirma una fecha concreta? Así queda registrado y le damos seguimiento.', 1);


-- ═══════════════════════════════════════════════════════════════
-- NEGOCIACION_FRACCIONAMIENTO: transiciones @decision_engine
-- ═══════════════════════════════════════════════════════════════

INSERT INTO decision_rules (rule_id, campaign_id, state, intent, conditions, action, action_params, next_state, needs_llm, strategy_prompt, events, priority) VALUES
('bam30__fracc__rechaza_todo', 'bam_mora30', 'NEGOCIACION_FRACCIONAMIENTO', 'rechaza_todo',
 '{}',
 'close_no_agreement', '{}', 'CIERRE_SIN_ACUERDO', TRUE,
 'El cliente rechazó todas las opciones (total, mínimo, fraccionamiento). Haz un último intento breve: menciona que su historial crediticio se puede ver afectado en los burós. Si insiste, respeta su decisión y despídete cordialmente. Máximo 2 oraciones.',
 '[{"event_type": "LAST_ATTEMPT", "priority": "medium"}]',
 10);


-- ═══════════════════════════════════════════════════════════════
-- NEGOCIACION_OBJECIONES: transiciones @decision_engine
-- ═══════════════════════════════════════════════════════════════

INSERT INTO decision_rules (rule_id, campaign_id, state, intent, conditions, action, action_params, next_state, needs_llm, strategy_prompt, priority) VALUES
('bam30__obj__acepta_negociar_total', 'bam_mora30', 'NEGOCIACION_OBJECIONES', 'acepta_negociar',
 '{"days_past_due": {"op": "<=", "value": 15}}',
 'back_to_total', '{}', 'PAGO_TOTAL', FALSE, NULL, 20),

('bam30__obj__acepta_negociar_min', 'bam_mora30', 'NEGOCIACION_OBJECIONES', 'acepta_negociar',
 '{"days_past_due": {"op": ">", "value": 15}}',
 'back_to_minimum', '{}', 'PAGO_MINIMO', FALSE, NULL, 10),

('bam30__obj__insiste_rechazo', 'bam_mora30', 'NEGOCIACION_OBJECIONES', 'insiste_rechazo',
 '{"turn_count": {"op": ">=", "value": 6}}',
 'close_no_agreement', '{}', 'CIERRE_SIN_ACUERDO', FALSE, NULL, 20),

('bam30__obj__insiste_rechazo_early', 'bam_mora30', 'NEGOCIACION_OBJECIONES', 'insiste_rechazo',
 '{"turn_count": {"op": "<", "value": 6}}',
 'one_more_try', '{}', 'PAGO_MINIMO', TRUE,
 'Cliente insiste en rechazar pero aún es temprano en la conversación. Haz UN intento más ofreciendo el pago mínimo. Sé breve y respetuoso. Si vuelve a rechazar, cierra. Máximo 2 oraciones.',
 10),

('bam30__obj__quiere_fraccionar', 'bam_mora30', 'NEGOCIACION_OBJECIONES', 'quiere_fraccionar',
 '{}',
 'go_to_fraction', '{}', 'NEGOCIACION_FRACCIONAMIENTO', FALSE, NULL, 10),

('bam30__obj__pide_tiempo', 'bam_mora30', 'NEGOCIACION_OBJECIONES', 'pide_tiempo',
 '{}',
 'push_for_date', '{}', 'ASEGURAR_FECHA_HORA', FALSE, NULL, 10),

('bam30__obj__nueva_objecion', 'bam_mora30', 'NEGOCIACION_OBJECIONES', 'nueva_objecion',
 '{}',
 'handle_new_objection', '{}', 'NEGOCIACION_OBJECIONES', TRUE,
 'El cliente presenta una nueva objeción. Escucha y valida su sentimiento. Luego redirige hacia una opción de pago (mínimo o fraccionamiento). No discutas. No juzgues. Máximo 2 oraciones.',
 5);

INSERT INTO response_templates (rule_id, template_text, variant) VALUES
('bam30__obj__acepta_negociar_total', 'Qué bueno. Su saldo pendiente es de {amount_due} quetzales. ¿Puede realizarlo hoy o mañana?', 1),
('bam30__obj__acepta_negociar_min', 'Muy bien. Su pago mínimo es de {minimum_payment} quetzales. ¿Podemos contar con ese pago?', 1),
('bam30__obj__insiste_rechazo', 'Entiendo y respeto su decisión. Recuerde que puede contactarnos al 23-38-65-65 cuando desee regularizar. Que tenga buen día.', 1),
('bam30__obj__quiere_fraccionar', 'Claro, lo que podemos hacer es fraccionar el pago. ¿Qué monto podría abonar en los próximos días?', 1),
('bam30__obj__pide_tiempo', '¿Me confirma una fecha concreta para su pago? Así queda registrado.', 1);


-- ═══════════════════════════════════════════════════════════════
-- ASEGURAR_FECHA_HORA: transición @decision_engine
-- ═══════════════════════════════════════════════════════════════

INSERT INTO decision_rules (rule_id, campaign_id, state, intent, conditions, action, action_params, next_state, needs_llm, strategy_prompt, priority) VALUES
('bam30__fecha__cambia_opinion', 'bam_mora30', 'ASEGURAR_FECHA_HORA', 'cambia_opinion',
 '{}',
 'recover_commitment', '{}', 'NEGOCIACION_OBJECIONES', TRUE,
 'El cliente cambió de opinión al momento de confirmar fecha. Valida su duda. Pregunta qué le preocupa. Ofrece flexibilidad en la fecha. No presiones. Máximo 2 oraciones.',
 10);
