-- ============================================================
-- Seed: Campaña de Cobranza Q2 - Tarjeta de Crédito
-- Ejemplo real de cómo se carga conocimiento en el Decision Engine
-- ============================================================

-- Producto
INSERT INTO products (product_code, name, max_plan_months, min_payment_pct, interest_rate, allows_discount, max_discount_pct) VALUES
('TC-GOLD',   'Tarjeta Gold',     6,  10.00, 3.50, FALSE, 0),
('TC-PLAT',   'Tarjeta Platinum', 12, 5.00,  2.80, TRUE,  15.00),
('PP-STD',    'Préstamo Personal', 12, 8.00,  4.20, TRUE,  10.00);

-- Campaña
INSERT INTO campaigns (campaign_id, name, channel) VALUES
('cobranza_tc_q2', 'Cobranza TC Q2 2026', 'voice');

-- ─── REGLAS: Estado "negotiation", Intent "wants_payment_plan" ───

INSERT INTO decision_rules (rule_id, campaign_id, state, intent, conditions, action, action_params, product_code, priority) VALUES
-- Mora baja + segmento premium → plan corto
('cob_q2__plan__dpd60_ab', 'cobranza_tc_q2', 'negotiation', 'wants_payment_plan',
 '{"days_past_due": {"op": "<=", "value": 60}, "segment": {"op": "in", "value": ["A","B"]}}',
 'offer_plan', '{"months": 3, "amount_per_month": "outstanding_balance / 3"}',
 NULL, 30),

-- Mora baja + segmento regular → plan medio
('cob_q2__plan__dpd60_cd', 'cobranza_tc_q2', 'negotiation', 'wants_payment_plan',
 '{"days_past_due": {"op": "<=", "value": 60}, "segment": {"op": "in", "value": ["C","D"]}}',
 'offer_plan', '{"months": 6, "amount_per_month": "outstanding_balance / 6"}',
 NULL, 20),

-- Mora media → plan largo
('cob_q2__plan__dpd90', 'cobranza_tc_q2', 'negotiation', 'wants_payment_plan',
 '{"days_past_due": {"op": "<=", "value": 90}, "days_past_due_min": {"op": ">", "value": 60}}',
 'offer_plan', '{"months": 6, "amount_per_month": "outstanding_balance / 6"}',
 NULL, 15),

-- Mora alta → escalar a supervisor
('cob_q2__plan__dpd_over90', 'cobranza_tc_q2', 'negotiation', 'wants_payment_plan',
 '{"days_past_due": {"op": ">", "value": 90}}',
 'escalate_supervisor', '{"reason": "high_dpd_plan_request"}',
 NULL, 10);

-- ─── TEMPLATES para cada regla ───

INSERT INTO response_templates (rule_id, template_text, variant, tone) VALUES
-- Plan 3 meses
('cob_q2__plan__dpd60_ab', 'Puedo ofrecerle un plan de {months} cuotas de {amount_per_month} pesos mensuales. ¿Le interesa que procedamos?', 1, 'neutral'),
('cob_q2__plan__dpd60_ab', 'Tenemos disponible para usted un plan de {months} meses. Cada cuota sería de {amount_per_month} pesos. ¿Desea que lo activemos?', 2, 'neutral'),
('cob_q2__plan__dpd60_ab', 'Le puedo armar un plan a {months} meses por {amount_per_month} pesos mensuales, sin costo adicional. ¿Qué le parece?', 3, 'empathetic'),

-- Plan 6 meses segmento C/D
('cob_q2__plan__dpd60_cd', 'Para su caso tengo un plan de {months} meses con cuotas de {amount_per_month} pesos. ¿Le gustaría tomarlo?', 1, 'neutral'),
('cob_q2__plan__dpd60_cd', 'Puedo ofrecerle pagos divididos en {months} cuotas de {amount_per_month} pesos cada una. ¿Le funciona?', 2, 'neutral'),
('cob_q2__plan__dpd60_cd', 'Entiendo la situación. Tengo una opción a {months} meses de {amount_per_month} pesos mensuales que le puede ayudar. ¿Lo revisamos?', 3, 'empathetic'),

-- Plan mora media
('cob_q2__plan__dpd90', 'Revisando su cuenta, puedo ofrecerle un plan especial de {months} cuotas de {amount_per_month} pesos. Es importante que podamos regularizar su situación. ¿Procedemos?', 1, 'firm'),
('cob_q2__plan__dpd90', 'Tengo una alternativa de {months} pagos de {amount_per_month} pesos para ayudarle a ponerse al corriente. ¿Le interesa?', 2, 'neutral'),

-- Escalamiento mora alta
('cob_q2__plan__dpd_over90', 'Dado su caso particular, necesito transferirlo con un ejecutivo especializado que podrá ofrecerle las mejores opciones. Un momento por favor.', 1, 'neutral'),
('cob_q2__plan__dpd_over90', 'Para darle la mejor solución posible, permítame comunicarlo con un especialista que tiene opciones adicionales para su situación.', 2, 'empathetic');


-- ─── REGLAS: Estado "negotiation", Intent "asks_balance" ───

INSERT INTO decision_rules (rule_id, campaign_id, state, intent, conditions, action, action_params, priority) VALUES
('cob_q2__balance', 'cobranza_tc_q2', 'negotiation', 'asks_balance',
 '{}', 'inform_balance', '{}', 10);

INSERT INTO response_templates (rule_id, template_text, variant) VALUES
('cob_q2__balance', 'Su saldo vencido actual es de {outstanding_balance} pesos, con {days_past_due} días de atraso.', 1),
('cob_q2__balance', 'Tiene un pendiente de {outstanding_balance} pesos. Lleva {days_past_due} días desde la fecha de corte.', 2);


-- ─── REGLAS: Estado "greeting", Intent "identifies_self" ───

INSERT INTO decision_rules (rule_id, campaign_id, state, intent, conditions, action, action_params, priority) VALUES
('cob_q2__greet_confirmed', 'cobranza_tc_q2', 'greeting', 'identifies_self',
 '{}', 'confirm_identity_and_inform', '{}', 10);

INSERT INTO response_templates (rule_id, template_text, variant) VALUES
('cob_q2__greet_confirmed', 'Perfecto {client_name}, le llamo respecto a su cuenta de {product_name}. Tiene un saldo pendiente de {outstanding_balance} pesos. ¿Me permite comentarle las opciones que tenemos?', 1),
('cob_q2__greet_confirmed', 'Gracias {client_name}. El motivo de mi llamada es sobre su {product_name}, donde tiene un balance de {outstanding_balance} pesos pendiente. Me gustaría revisar con usted algunas alternativas.', 2);


-- ─── REGLAS: Estado "closing", Intent "accepts" ───

INSERT INTO decision_rules (rule_id, campaign_id, state, intent, conditions, action, action_params, priority) VALUES
('cob_q2__close_accept', 'cobranza_tc_q2', 'closing', 'accepts',
 '{}', 'confirm_agreement', '{}', 10);

INSERT INTO response_templates (rule_id, template_text, variant) VALUES
('cob_q2__close_accept', 'Excelente {client_name}. Queda registrado su compromiso. Recibirá un mensaje con los detalles. ¿Hay algo más en lo que pueda ayudarle?', 1),
('cob_q2__close_accept', 'Perfecto, queda formalizado. Le enviaremos la confirmación por mensaje. ¿Tiene alguna otra duda?', 2);


-- ─── OBJECTION HANDLERS ───

INSERT INTO objection_handlers (objection_id, campaign_id, objection_type, segment_filter, conditions, action, action_params, response_templates, priority) VALUES

('cob_q2__obj__cant_pay_low', 'cobranza_tc_q2', 'cant_pay', NULL,
 '{"days_past_due": {"op": "<=", "value": 60}}',
 'offer_minimum', '{"min_amount": "outstanding_balance * 0.10"}',
 ARRAY[
     'Entiendo su situación. ¿Sería posible al menos un abono de {min_amount} pesos para mantener su cuenta al corriente?',
     'Comprendo. Una opción es hacer un pago parcial de {min_amount} pesos por ahora. Eso nos ayudaría a mantener su historial. ¿Le es posible?'
 ], 20),

('cob_q2__obj__cant_pay_high', 'cobranza_tc_q2', 'cant_pay', NULL,
 '{"days_past_due": {"op": ">", "value": 60}}',
 'escalate_supervisor', '{"reason": "cant_pay_high_dpd"}',
 ARRAY[
     'Entiendo que es una situación difícil. Permítame transferirlo con un especialista que tiene opciones adicionales para ayudarle.',
     'Comprendo su situación. Voy a comunicarlo con un ejecutivo que puede revisar alternativas especiales para su caso.'
 ], 10),

('cob_q2__obj__already_paid', 'cobranza_tc_q2', 'already_paid', NULL,
 '{}',
 'verify_payment', '{}',
 ARRAY[
     '¿Podría indicarme la fecha y el monto del pago? Así verifico que se haya aplicado correctamente.',
     'Permítame verificar. ¿Recuerda cuándo y por cuánto realizó el pago?'
 ], 20),

('cob_q2__obj__not_interested', 'cobranza_tc_q2', 'not_interested', ARRAY['A','B'],
 '{}',
 'retention_pitch', '{}',
 ARRAY[
     'Entiendo. Solo quiero asegurarme de que conozca que tenemos opciones flexibles. Evitar que su cuenta pase a una etapa más avanzada le conviene. ¿Me permite 30 segundos?',
     'Lo comprendo. Antes de colgar, ¿me permite mencionarle una opción que podría evitar cargos adicionales? Son solo 30 segundos.'
 ], 20),

('cob_q2__obj__not_interested_low', 'cobranza_tc_q2', 'not_interested', ARRAY['C','D'],
 '{}',
 'schedule_callback', '{}',
 ARRAY[
     'Está bien. ¿Hay un mejor momento para volver a contactarle?',
     'Entiendo. ¿Le parece si le llamamos en otro momento? ¿Cuándo le conviene?'
 ], 10);
