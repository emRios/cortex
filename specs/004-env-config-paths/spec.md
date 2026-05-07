# Feature Specification: Configuración de Rutas del Adapter por Variables de Entorno

**Feature Branch**: `004-env-config-paths`
**Created**: 2026-05-07
**Status**: Draft
**Source of Truth**: `docs/CORTEX_ACUERDOS.md` | `specs/003-adapter-bootstrap-validation/contracts/classifier-contract.md`

---

## User Scenarios & Testing *(mandatory)*

### User Story 1 — Configuración por variable de entorno sin cambiar código (Priority: P1)

Ops configura las rutas del adapter en el entorno de despliegue (Docker, Kubernetes, systemd) exportando variables de entorno. El sistema arranca correctamente sin pasar parámetros en el código de instanciación.

**Por qué esta prioridad**: El hardcode de paths absolutos en código impide desplegar el mismo artefacto en múltiples entornos (dev, staging, prod). La configuración por entorno es el patrón estándar para aplicaciones 12-factor.

**Independent Test**: Instanciar `IntentClassifierAdapter()` sin parámetros, con `CORTEX_BUNDLE_DIR` y `CORTEX_ONNX_DIR` definidas en el entorno. Verificar que arranca correctamente usando esas rutas.

**Acceptance Scenarios**:

1. **Given** `CORTEX_BUNDLE_DIR=/srv/bundles/intent_v1` y `CORTEX_ONNX_DIR=/opt/models/bge-m3` definidas en el entorno, **When** se instancia `IntentClassifierAdapter()` sin argumentos, **Then** el adapter carga bundle desde `/srv/bundles/intent_v1` y ONNX desde `/opt/models/bge-m3`.

2. **Given** `CORTEX_BUNDLE_DIR=/srv/bundles/intent_v1` definida en el entorno pero `CORTEX_ONNX_DIR` no definida, **When** se instancia `IntentClassifierAdapter()`, **Then** el adapter usa la ruta ONNX por defecto del sistema (fallback documentado) sin error.

3. **Given** ninguna variable de entorno definida ni parámetros explícitos, **When** se instancia `IntentClassifierAdapter()`, **Then** se levanta `MissingBundleConfigurationError` con mensaje que indica cómo corregirlo.

---

### User Story 2 — Parámetro explícito toma precedencia sobre variable de entorno (Priority: P1)

Un test de integración o un script puntual pasa rutas explícitas al constructor. La variable de entorno del sistema no debe interferir.

**Por qué esta prioridad**: La precedencia parámetro > env > default es el contrato que permite coexistencia de tests unitarios (con paths de test) y el proceso productivo (con variables de entorno), sin que uno rompa al otro.

**Independent Test**: Con `CORTEX_BUNDLE_DIR=/env/path` definida, instanciar `IntentClassifierAdapter(bundle_dir="/explicit/path")`. Verificar que se usa `/explicit/path`, no `/env/path`.

**Acceptance Scenarios**:

1. **Given** `CORTEX_BUNDLE_DIR=/env/bundle` definida en el entorno, **When** se instancia `IntentClassifierAdapter(bundle_dir="/explicit/bundle")`, **Then** el adapter usa `/explicit/bundle` para el bundle y la variable de entorno es ignorada para ese parámetro.

2. **Given** `CORTEX_ONNX_DIR=/env/onnx` definida en el entorno, **When** se instancia `IntentClassifierAdapter(bundle_dir="...", onnx_dir="/explicit/onnx")`, **Then** el adapter usa `/explicit/onnx` para ONNX y la variable de entorno es ignorada para ese parámetro.

---

### User Story 3 — Error claro cuando bundle_dir no está configurado por ningún medio (Priority: P1)

Si Ops olvidó definir `CORTEX_BUNDLE_DIR` y el código no pasa `bundle_dir` explícito, el sistema falla con un error accionable que indica exactamente cómo resolverlo.

**Por qué esta prioridad**: Evita arranques silenciosos con paths incorrectos. El error debe ser lo suficientemente descriptivo para que cualquier persona de Ops resuelva el problema sin consultar el código fuente.

**Independent Test**: Instanciar `IntentClassifierAdapter()` sin parámetros ni variable de entorno. Verificar que levanta `MissingBundleConfigurationError` con mensaje que menciona `CORTEX_BUNDLE_DIR` y el parámetro `bundle_dir`.

**Acceptance Scenarios**:

1. **Given** `CORTEX_BUNDLE_DIR` no definida en el entorno y `bundle_dir` no pasado al constructor, **When** se intenta instanciar el adapter, **Then** se levanta `MissingBundleConfigurationError` antes de cualquier operación de filesystem, con mensaje que indica las dos opciones de resolución: definir `CORTEX_BUNDLE_DIR` o pasar `bundle_dir` explícito.

2. **Given** `CORTEX_BUNDLE_DIR=""` (string vacío) en el entorno, **When** se intenta instanciar el adapter, **Then** se levanta `MissingBundleConfigurationError` (string vacío se trata como no definida).

---

### User Story 4 — Documentación operacional actualizada (Priority: P2)

El equipo de Ops puede consultar la documentación y saber exactamente qué variables de entorno configurar, en qué orden toma precedencia cada fuente, y cómo se integra con GoldenBridge.

**Por qué esta prioridad**: Sin documentación actualizada, la feature no es operable en producción aunque funcione técnicamente.

**Independent Test**: `docs/CORTEX_FUNCIONAMIENTO.md` tiene una sección de configuración por ambiente con tabla de precedencia. Los docs de integración con GoldenBridge reflejan `CORTEX_BUNDLE_DIR` y `CORTEX_ONNX_DIR` como variables de entorno en lugar de paths hardcodeados.

**Acceptance Scenarios**:

1. **Given** la documentación actualizada, **When** un ingeniero de Ops la consulta, **Then** puede encontrar en una sola sección la tabla de precedencia, los nombres de las variables de entorno, sus valores por defecto y ejemplos de configuración para Docker y Kubernetes.

---

### Edge Cases

- ¿Qué pasa si `CORTEX_BUNDLE_DIR` contiene un path que no existe? → El error viene de las validaciones de integridad existentes (spec 003), no de esta feature. `MissingBundleConfigurationError` solo se levanta cuando la ruta no está configurada por ningún medio.
- ¿Qué pasa si `CORTEX_ONNX_DIR` está definida pero `CORTEX_BUNDLE_DIR` no? → Se levanta `MissingBundleConfigurationError` para `bundle_dir`. La presencia de `CORTEX_ONNX_DIR` no tiene efecto si `bundle_dir` no está resuelto.
- ¿Qué pasa si ambas variables de entorno y ambos parámetros están presentes? → Los parámetros explícitos ganan en ambos casos. Las variables de entorno se ignoran.
- ¿Las variables de entorno se validan como paths válidos? → No; solo se verifica que no estén vacías. La validación del contenido (archivo existente, metadata coherente, etc.) la hacen las validaciones de integridad existentes de spec 003.
- ¿El valor de `MODEL_DIR` en `config.py` se elimina o solo se redefine? → Se redefine: `MODEL_DIR` pasa a resolverse desde `CORTEX_ONNX_DIR` si está definida, y mantiene `/opt/models/bge-m3-onnx` como fallback si no. El hardcode deja de ser el único mecanismo, pero el valor por defecto no cambia.

---

## Requirements *(mandatory)*

### Functional Requirements

- **FR-001**: El adapter DEBE resolver `bundle_dir` siguiendo esta precedencia: (1) parámetro explícito en `__init__`, (2) variable de entorno `CORTEX_BUNDLE_DIR`, (3) error `MissingBundleConfigurationError`.
- **FR-002**: El adapter DEBE resolver `onnx_dir` siguiendo esta precedencia: (1) parámetro explícito en `__init__`, (2) variable de entorno `CORTEX_ONNX_DIR`, (3) valor por defecto del sistema (`MODEL_DIR`).
- **FR-003**: Si `bundle_dir` no está disponible por ninguno de los medios de FR-001, el adapter DEBE levantar `MissingBundleConfigurationError` (subclase de `AdapterBootstrapError`) con un mensaje que mencione explícitamente las dos opciones de configuración: definir `CORTEX_BUNDLE_DIR` o pasar `bundle_dir` explícito.
- **FR-004**: Un string vacío en `CORTEX_BUNDLE_DIR` DEBE tratarse equivalente a variable no definida (levanta `MissingBundleConfigurationError`).
- **FR-005**: La firma pública de `__init__` DEBE cambiar `bundle_dir` de obligatorio a opcional (con default `None`). Los callers existentes que pasan `bundle_dir` explícito NO deben cambiar su código.
- **FR-006**: `MODEL_DIR` en `config.py` DEBE resolverse desde `CORTEX_ONNX_DIR` si está definida. Si `CORTEX_ONNX_DIR` no está definida, `MODEL_DIR` mantiene `/opt/models/bge-m3-onnx` como valor de fallback (compatibilidad retroactiva con instalaciones existentes). El hardcode deja de ser el único mecanismo; `CORTEX_ONNX_DIR` tiene precedencia.
- **FR-007**: Las validaciones de integridad de spec 003 (versión, clases, dimensión) DEBEN seguir ejecutándose sin cambios después de la resolución de rutas.
- **FR-008**: El contrato `classify_intent()` y `RouterResult` NO deben modificarse (Constitution Principio I — Plano 3 byte-idéntico).
- **FR-009**: Los documentos `docs/CORTEX_FUNCIONAMIENTO.md`, `docs/PROMPT_INTEGRACION_GB.md` y `docs/PLAN_INTEGRACION_GB_COLD_START.md` DEBEN actualizarse para reflejar la configuración por variables de entorno.
- **FR-010**: El contrato `classifier-contract.md` DEBE bumpearse a v1.3.0 con changelog detallando el cambio en la firma del constructor y las variables de entorno soportadas.

### Key Entities

- **`MissingBundleConfigurationError`**: Nueva excepción tipada, subclase de `AdapterBootstrapError`. Indica que `bundle_dir` no está configurado por ningún medio. Mensaje incluye los dos mecanismos de configuración disponibles.
- **`CORTEX_BUNDLE_DIR`**: Variable de entorno que provee la ruta al directorio del bundle ML. Obligatoria si `bundle_dir` no se pasa explícito.
- **`CORTEX_ONNX_DIR`**: Variable de entorno que provee la ruta al directorio del modelo ONNX. Opcional; si no está definida, se usa el fallback `MODEL_DIR`.
- **`MODEL_DIR`**: Constante en `config.py` que representa la ruta ONNX por defecto. Se resuelve desde `CORTEX_ONNX_DIR` si está definida; de lo contrario, mantiene `/opt/models/bge-m3-onnx` como fallback retrocompatible.

---

## Success Criteria *(mandatory)*

### Measurable Outcomes

- **SC-001**: Un operador puede desplegar el adapter en un entorno nuevo definiendo solo `CORTEX_BUNDLE_DIR` (y opcionalmente `CORTEX_ONNX_DIR`) sin modificar código fuente.
- **SC-002**: Los 4 casos de test de precedencia de configuración pasan: parámetro explícito gana sobre env, env gana sobre default, default cuando no hay env, error cuando falta bundle_dir.
- **SC-003**: Los tests existentes del adapter (specs 001-003) siguen pasando después de implementar esta feature. `test_init_requires_bundle_dir` se actualiza como consecuencia directa de FR-005: cambia la expectativa de `TypeError` a `MissingBundleConfigurationError`, verificando el mismo escenario con el error correcto. El resto de los 36 tests no se modifica.
- **SC-004**: El mensaje de `MissingBundleConfigurationError` permite a un operador resolver el problema sin consultar el código fuente (menciona explícitamente las dos acciones disponibles).
- **SC-005**: La documentación de integración con GoldenBridge no contiene paths absolutos hardcodeados; usa variables de entorno como mecanismo de configuración.

---

## Assumptions

- `bundle_dir` cambia de parámetro obligatorio a opcional (default `None`) en el constructor. Los callers que hoy lo pasan explícito no se ven afectados.
- El fallback de `MODEL_DIR` cuando ni `CORTEX_ONNX_DIR` ni `onnx_dir` explícito están disponibles es `/opt/models/bge-m3-onnx` (valor original). Se mantiene por compatibilidad retroactiva con instalaciones existentes que no definen la variable de entorno.
- Los documentos `docs/PROMPT_INTEGRACION_GB.md` y `docs/PLAN_INTEGRACION_GB_COLD_START.md` existen y contienen secciones de configuración del adapter que referencian paths. Si alguno no existe, se omite sin bloquear la feature.
- Las variables de entorno son strings; la validación de que el path existe en disco la hacen las validaciones de integridad existentes, no esta feature.
- No se requiere recarga dinámica de variables de entorno en runtime — la resolución ocurre exactamente una vez en `__init__` (Plano 2).

---

## Clarifications

### Session 2026-05-07

- Q: ¿Cuál debe ser el valor de `MODEL_DIR` cuando ni `CORTEX_ONNX_DIR` ni `onnx_dir` explícito están definidos? → A: Mantener `/opt/models/bge-m3-onnx` como fallback (compatibilidad retroactiva — Opción A).
- Q: ¿Está en scope actualizar `test_init_requires_bundle_dir` como parte de esta feature? → A: Sí — el test cambia `TypeError` → `MissingBundleConfigurationError` como consecuencia directa de FR-005; el escenario verificado es el mismo (Opción A).
