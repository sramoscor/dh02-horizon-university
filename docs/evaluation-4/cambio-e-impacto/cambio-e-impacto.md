# CR-02 — Cambio y análisis de impacto

**Proyecto:** DH-02 · Sistema de Gestión de Mantenimiento y Órdenes de Trabajo del Campus
**Solicitud de cambio:** CR-02 · «De reparar fallas a programar prevención»
**Solicita:** María Fernanda Gómez, Oficina de Instalaciones y Operaciones del Campus
**Punto de partida:** incremento de la Evaluación 3 (rama `eval-3-increment`)

## 1. Qué pidió el cliente

La nueva política de la Oficina exige inspeccionar activos y espacios **antes** de que aparezca una falla. Los
reportes reactivos siguen existiendo; los planes preventivos agregan **otro origen de trabajo**.

```
Plan recurrente ─► Orden preventiva ─► Inspección (lista y hallazgos) ─► si hay defecto: trabajo correctivo
(activo o ubicación)  (personal calificado)                                 relacionado con la inspección
```

El supervisor necesita ver vencimientos, resultados e historial. **No se pide** una plataforma completa de
activos, sensores reales ni un sistema de compras.

> **Fuente.** El equipo no recibió la ficha CR-02 en Markdown. Las reglas salen de las diapositivas 5 y 6 de
> «Solicitudes de cambio DH-01–DH-05» y de las diapositivas 3 y 12 del enunciado de la Evaluación 4. Lo que esas
> fuentes no precisan quedó como **supuesto** (sección 3) y como **pregunta para el cliente** (sección 4). Si la
> ficha aparece, se revisan los supuestos contra ella.

## 2. Reglas del cambio (IDs usados en código, pruebas y trazabilidad)

| ID | Regla | Fuente |
|---|---|---|
| CR-02-BR-01 | Un plan recurrente se define sobre una **ubicación** y una **categoría**, con una frecuencia y una lista de chequeo. | Diap. 5 «Plan recurrente · activo o ubicación» |
| CR-02-BR-02 | Plan + período generan **como máximo una** orden preventiva. Regenerar el mismo período no duplica trabajo. | Diap. 6 «Generación repetible · sin duplicar el período»; enunciado diap. 12 |
| CR-02-BR-03 | Una orden preventiva **no se completa** sin la lista de chequeo respondida y, si hay defectos, sus hallazgos. | Diap. 6 «No completar sin lista o hallazgos aplicables» |
| CR-02-BR-04 | Una inspección con algún defecto genera una **orden correctiva vinculada** a esa inspección. | Diap. 5 y 6; enunciado diap. 12 «Inspección fallida → correctivo vinculado» |
| CR-02-BR-05 | **Modificar o suspender** un plan no borra órdenes anteriores; la suspensión registra **motivo y fecha**. | Diap. 6 «Regla clave» |
| CR-02-BR-06 | Un plan suspendido **no genera** órdenes nuevas. | Consecuencia de BR-05 («suspensión») |
| CR-02-BR-07 | La inspección registrada **no se reemplaza** ni se edita: «su historia no se reemplaza». | Diap. 6 (título) |
| — | Los reportes reactivos continúan: el flujo de la Evaluación 3 no cambia. | Diap. 5 (subtítulo) |

## 3. Supuestos del equipo (no confirmados por el cliente)

| ID | Supuesto | Consecuencia en el software |
|---|---|---|
| SUP-01 | El correctivo se crea **automáticamente** al registrar una inspección fallida, en la misma transacción. No espera a que un coordinador lo apruebe. | `PreventiveMaintenanceService.record_inspection` → `_create_corrective` (E4-ADR-012) |
| SUP-02 | Solo el **supervisor** con alcance define, modifica, suspende o reanuda planes. El **coordinador** con alcance puede generar el período. | `PLAN_TRANSITIONS`, `AuthorizationService.plan_relations` |
| SUP-03 | Una orden preventiva o correctiva no tiene solicitante. La confirma el **representante del edificio** o el **supervisor** con alcance (`PLAN_SUPERVISOR`). Quien la ejecutó no puede confirmarla (se conserva H-03). | `work_order_relations`, `CONFIRMERS` |
| SUP-04 | Frecuencias de 1, 3, 6 o 12 meses. El calendario del plan empieza el primer día de un mes; el período se identifica por `AAAA-MM` de su primer mes. | `domain/preventive.py: parse_frequency, parse_start, period_containing` |
| SUP-05 | La orden preventiva tiene urgencia LOW y **vence al terminar su período** (no usa el SLA por urgencia). | `Period.due_at`, `PREVENTIVE_URGENCY` |
| SUP-06 | Se puede generar el período vigente, uno anterior (ponerse al día) o el siguiente (adelantar); no más allá. | `resolve_period` |
| SUP-07 | El técnico **propone** la urgencia del correctivo (MEDIUM por defecto); su plazo sale de la política de SLA vigente. | `parse_corrective_urgency`, `SlaPolicy.due_at` |
| SUP-08 | La frecuencia, ubicación, categoría e inicio de un plan **no se modifican**: eso es otro plan. Se modifican título y lista. | `update_plan` → 422 |
| SUP-09 | Suspender **no cancela** las órdenes ya generadas, y reanudar **no genera** los períodos saltados. | `suspend`, `resume`; T-CR02-04 |
| SUP-10 | Una inspección produce **un** correctivo con todos sus defectos (no uno por defecto). | `uq_work_order_source_inspection` |
| SUP-11 | «Activo» se interpreta como ubicación + categoría (no hay registro de activos, que está fuera de alcance según el RFP §10 y la CR). | `preventive_plan.location_id`, `category` |
| SUP-12 | El «personal calificado» es el mismo criterio de la Evaluación 3: especialidad por categoría y disponibilidad (E2-AS-01). | Se reutiliza `AssignmentPolicy` sin cambios |

## 4. Preguntas para el cliente

1. ¿El correctivo debe crearse solo, o el coordinador debe revisar la inspección antes de crearlo? (SUP-01)
2. ¿Quién cierra una preventiva: el representante del edificio, el supervisor o ambos? (SUP-03)
3. ¿Qué frecuencias usa la Oficina? ¿Hay planes por semanas o por horas de uso? (SUP-04)
4. ¿Hasta cuándo debe hacerse la inspección de un período: al final del período o antes? (SUP-05)
5. Al suspender un plan, ¿se cancelan las órdenes pendientes? Al reanudar, ¿se recuperan los períodos perdidos? (SUP-09)
6. ¿Se necesita un correctivo por defecto o uno por inspección? (SUP-10)
7. ¿Un «activo» es algo más que la ubicación y la categoría, por ejemplo un equipo con código? (SUP-11)

## 5. Análisis de impacto: qué se conserva y qué cambia

| Zona | Base anterior (Evaluación 3) | Cambio CR-02 | Evidencia |
|---|---|---|---|
| **Proceso** | Solicitud → triaje → orden → asignación → ejecución → confirmación. | Nuevo origen: **plan → orden preventiva por período → inspección → correctivo**. Desde la creación de la orden en adelante se usa **el mismo** ciclo de vida (asignar, iniciar, bloquear, completar, confirmar). El flujo reactivo **no cambia**. | Diagramas de estados y secuencia ([diagramas](../diagramas-y-trazabilidad/diagramas.md)); T-CR02-02, T-CR02-07, T-FUN-01 |
| **Datos** | `work_order` siempre tenía solicitud y triaje (`NOT NULL`). | Tablas nuevas `preventive_plan` e `inspection_record`. `work_order` gana `origin`, `plan_id`, `period_key`, `source_inspection_id` y una **copia de la lista de chequeo**. `request_id`/`triage_id` pasan a opcionales **solo** si la orden no es reactiva (restricción `ck_work_order_origin`). Índices únicos: plan + período y un correctivo por inspección. | `poc/migrations/versions/0002_preventive_plans.py`; T-CR02-06 |
| **Datos previos** | Órdenes reactivas de la E3. | **Sin migración de filas:** el valor por defecto `REACTIVE` ya describe todas las órdenes existentes y cumple la restricción nueva. La migración no reescribe ni borra nada. | T-CR02-06: 0001 → 0002 deja las órdenes idénticas y con los mismos conteos |
| **Módulos** | Solicitudes, Triaje, Órdenes de Trabajo, Asignación, Políticas, Auditoría, Notificaciones (outbox). | Módulo **nuevo** «Mantenimiento preventivo» (`PreventiveMaintenanceService`), que **coordina** y reutiliza: tabla de transiciones, `AssignmentPolicy`, `SlaPolicy`, auditoría, outbox e idempotencia. Órdenes de Trabajo **se amplía** (origen, linaje, la preventiva exige inspección para completarse). Triaje, Solicitudes, Políticas y Notificaciones **se mantienen**. | [Vista de componentes](../diagramas-y-trazabilidad/diagramas.md#2-componentes-antes-y-después); E4-ADR-010 |
| **Interfaces** | Contrato `/api/v1` de la E3. | Endpoints nuevos: `GET/POST /preventive-plans`, `GET /preventive-plans/{id}`, `POST …/revisions`, `…/suspensions`, `…/resumptions`, `…/generations`, `POST /work-orders/{id}/inspections`. Los existentes **no cambian de forma incompatible**: las respuestas de órdenes agregan campos (`origin`, `planId`, `periodKey`, `sourceInspectionId`, `lineage`). `GET /work-orders` acepta los filtros `origin` y `planId`. | `poc/backend/http/routes.py` |
| **Permisos** | Matriz §9.1 (rol + alcance + propiedad + estado + separación de funciones). | Planes: el supervisor define, suspende y modifica; el coordinador con alcance genera; el director solo lee; nadie más ve planes. Inspección: solo el técnico asignado, con la orden en progreso. Confirmación de preventivas y correctivas: representante del edificio o supervisor con alcance (`PLAN_SUPERVISOR`); **el ejecutor no confirma**. | T-CR02-05 |
| **Integraciones** | X-ID, X-DIR, X-NOTIFY simulados; outbox con worker. | **Sin impacto en los contratos externos.** Eventos nuevos en el outbox: `PreventiveWorkOrderGenerated` y `CorrectiveWorkOrderCreated`, con el mismo esquema y garantías (al menos una vez). | Outbox en T-CR02-02 |
| **Worker** | Entregas del outbox y refresco del directorio. «No crea órdenes» (§5.2). | **Cambia:** genera el período vigente de los planes activos cada `PREVENTIVE_GENERATION_SECONDS` (300 s), como actor de sistema y llamando al **mismo** servicio que la API. La unicidad la garantiza la base de datos, no el worker. | E4-ADR-011; T-CR02-01 (carrera supervisor + coordinador + worker) |
| **Despliegue** | Docker Compose: db, api, worker, web, mocks, migrate. | **Sin contenedores nuevos.** La migración 0002 la aplica el servicio `migrate` existente antes de iniciar la API. Variable nueva opcional `PREVENTIVE_GENERATION_SECONDS`. | `poc/docker-compose.yml` sin cambios; T-ENV-01 |
| **Interfaz (C-WEB)** | Páginas por rol. | Página nueva **Planes preventivos** (supervisor, coordinador, director). **Mi trabajo** muestra la lista de chequeo en preventivas. **Orden** y **Confirmaciones** muestran el origen y la cadena plan → inspección → correctivo. Sigue siendo solo cliente HTTP. | T-ARCH-01 (contrato `web-is-http-client`) |
| **Verificación** | 18 pruebas del catálogo PASSED en la E3. | 7 pruebas nuevas (T-CR02-01…07) y la suite completa de la E3 como regresión. | [`poc/evidence/SUMMARY.md`](../../../poc/evidence/SUMMARY.md) |

### Riesgos del cambio

| ID | Riesgo | Mitigación | Estado |
|---|---|---|---|
| R-CR02-1 | Dos generaciones simultáneas del mismo período (supervisor y worker) crean dos órdenes. | Índice único parcial `uq_work_order_plan_period`; la aplicación traduce la colisión a «ya existía». | Mitigado · T-CR02-01 (15 carreras de 3 generadores) |
| R-CR02-2 | Una inspección se guarda pero el correctivo no (o al revés). | Inspección, correctivo, auditoría y outbox en una sola transacción. | Mitigado · T-CR02-02 (fallo inyectado: 0 filas) |
| R-CR02-3 | Una orden preventiva activa bloquea un reporte reactivo legítimo en la misma ubicación y categoría (E2-ADR-003). | La preventiva declara un discriminador propio (`PM:<plan>:<período>`), como manda E2-ADR-003 para problemas distintos. | Mitigado · T-CR02-07 |
| R-CR02-4 | Cambiar la lista de chequeo altera inspecciones pasadas o en curso. | Cada orden guarda **su copia** de la lista al generarse. | Mitigado · T-CR02-04 |
| R-CR02-5 | Hacer opcionales `request_id`/`triage_id` debilita E2-ADR-001 para las órdenes reactivas. | `ck_work_order_origin`: una orden REACTIVE sigue exigiendo solicitud y triaje en la base de datos. | Mitigado · restricción en 0002 |
| R-CR02-6 | Los supuestos SUP-01…12 no coinciden con lo que quiere el cliente. | Están aislados en reglas puras y configuración; preguntas listas (sección 4). | **Abierto** |
| R-CR02-7 | El worker generó órdenes mientras el plan se suspendía. | La generación lee el plan con `FOR SHARE` y comprueba su estado en la misma transacción: una suspensión espera a que terminen las generaciones en curso, y las posteriores ven el plan suspendido. | Mitigado · T-CR02-04 (el worker respeta la suspensión); la carrera exacta suspensión/generación no tiene prueba propia |

## 6. Retroalimentación y pendientes de la Evaluación 3

El equipo no recibió retroalimentación escrita de la Evaluación 3 antes de esta entrega. Se tomaron como
pendientes los que el propio equipo declaró al cierre de la E3 (diapositiva 9 y `docs/evaluation-3/status-matrix.md`):

| Pendiente E3 | Estado en la E4 |
|---|---|
| Jobs del worker: atrasos (T-SLA-01) y cierre automático a 7 días hábiles | **Pendiente.** No se abordó: la E4 se concentró en CR-02. El worker sí incorporó un job nuevo (generación preventiva). |
| Pruebas P1: T-FUN-02 a 05, T-POL-02, T-SAF-01 | **Pendiente**, salvo lo que cubren indirectamente T-CR02-02/05 (completar, confirmar y reabrir en preventivas). |
| Escalamiento, reportes de recurrencia, reproceso de `DEAD_LETTER` | **Diseñado, no implementado.** |
| Proxy Nginx con TLS (D-10) | **Pendiente.** |
| `make test` fallaba al importar `backend` (detectado en la E4, H-10) | **Corregido** (`pythonpath` en `pyproject.toml`). |
| Los scripts no corrían en un clon de Windows (fin de línea CRLF, H-11) | **Corregido** (`.gitattributes`). |
| R-009, R-011, R-014 | Siguen abiertos; sin cambios. |
