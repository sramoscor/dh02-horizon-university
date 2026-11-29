# Decisiones de arquitectura — Evaluación 4 (CR-02)

Las decisiones de la Evaluación 2 y la E2-ADR-009 de la Evaluación 3 **no se borran**. Esta página agrega tres
decisiones nuevas para el cambio y marca el estado de cada una de las anteriores.

## Estado de las decisiones anteriores

| ADR | Decisión | Estado en la E4 | Qué cambió y por qué |
|---|---|---|---|
| E2-ADR-001 | Solicitud y orden separadas; la orden solo nace de un triaje aprobado | **Refinada** por E4-ADR-010 | Una orden **reactiva** sigue naciendo solo de un triaje (lo exige `ck_work_order_origin` en la base). Aparecen dos orígenes nuevos que no pasan por triaje: el plan (preventiva) y la inspección (correctiva). El propio ADR anticipaba «reconsiderar si cierta categoría puede generar órdenes automáticamente». |
| E2-ADR-002 | Monolito modular con worker | **Mantenida** | El cambio agrega un módulo dentro del mismo monolito y un job dentro del mismo worker. T-ARCH-01 sigue con 5 de 5 contratos. |
| E2-ADR-003 | Unicidad relacional de órdenes activas, con discriminador | **Mantenida y reutilizada** | Las preventivas y correctivas declaran un discriminador propio (`PM:<plan>:<período>`, `CORR:<inspección>`), que es justo el mecanismo de «problema distinto» del ADR. El mismo principio (la base decide, la aplicación traduce) se aplica en E4-ADR-011. |
| E2-ADR-004 | Outbox transaccional | **Mantenida** | Dos tipos de evento nuevos con las mismas garantías. |
| E2-ADR-005 | Políticas versionadas con Strategy | **Mantenida** | La asignación de preventivas y correctivas usa `AssignmentPolicy`; el plazo del correctivo, `SlaPolicy`. La preventiva guarda la versión de política vigente al generarse. |
| E2-ADR-006 | Identidad no es autorización | **Refinada** | Nueva relación `PLAN_SUPERVISOR` (supervisor con alcance sobre una orden sin solicitante) y relaciones sobre planes (`plan_relations`). La separación de funciones de H-03 se conserva: quien ejecutó no confirma. |
| E2-ADR-007 | Transiciones explícitas y auditoría atómica | **Mantenida y extendida** | Nueva tabla `PLAN_TRANSITIONS` (update, suspend, resume, generate) evaluada por el mismo `plan_transition`. Toda mutación del plan y la inspección se audita en la misma transacción. |
| E2-ADR-008 | Adaptadores y simulaciones | **Mantenida** | Sin integraciones nuevas: no hay sensores ni registro de activos (fuera de alcance de la CR). |
| E2-ADR-009 | C-WEB en Streamlit como cliente HTTP | **Mantenida** | Páginas nuevas sin acceso a la base ni al backend (contrato `web-is-http-client` KEPT). |

## E4-ADR-010 — Dónde vive el flujo preventivo

- **Estado:** aceptada · 2026-11-28 · Sebastián Brito
- **Contexto.** CR-02 agrega un origen de trabajo que coordina plan, período, inspección y correctivo. El
  incremento de la E3 tiene un módulo Órdenes de Trabajo (`WorkOrderService`) que ya resuelve asignación,
  bloqueos, SLA, confirmación, auditoría y outbox, y que supone que toda orden tiene una solicitud.
- **Alternativas.**
  - **A · Ampliar Órdenes de Trabajo.** Menos piezas, pero `WorkOrderService` pasaría a conocer planes,
    calendarios e inspecciones además del ciclo de vida de la orden.
  - **B · Módulo nuevo «Mantenimiento preventivo» que crea órdenes y reutiliza el resto.** Aísla la coordinación
    nueva; añade una interfaz interna (`load_order_context`, `work_order_dto`).
  - **C · Generar una solicitud sintética por cada período y pasarla por el triaje.** No toca el modelo de la
    orden, pero llena el triaje de «solicitudes» que nadie hizo, falsea el historial (una solicitud con un
    solicitante inventado) y exige que un coordinador apruebe trabajo ya aprobado en el plan.
- **Decisión.** **B.** `PreventiveMaintenanceService` (en `application/preventive.py`) gestiona planes, genera
  órdenes, registra inspecciones y crea correctivos. Las reglas puras viven en `domain/preventive.py`. A partir
  de la creación, una preventiva o correctiva es una **orden de trabajo normal**: la asigna, ejecuta y confirma
  `WorkOrderService` con la tabla de transiciones de siempre. La orden gana un campo `origin`
  (`REACTIVE | PREVENTIVE | CORRECTIVE`) y sus vínculos (`plan_id`, `period_key`, `source_inspection_id`).
- **Consecuencias.** No se duplica la lógica de la orden; el cambio en `WorkOrderService` se limita a: leer el
  origen, exigir la inspección antes de completar una preventiva y mostrar el linaje. A cambio, `request_id` y
  `triage_id` dejan de ser obligatorios en la base, así que la invariante de E2-ADR-001 pasa a una restricción
  condicional (`ck_work_order_origin`). Como no hay solicitante, se necesitó definir quién confirma (SUP-03,
  relación `PLAN_SUPERVISOR`).
- **Comprobación.** T-CR02-02 (la correctiva se asigna con la política existente; la preventiva se completa y se
  confirma con las transiciones existentes), T-CR02-07 y la suite de regresión de la E3; T-ARCH-01.
- **Reconsiderar si.** El cliente pide un registro de activos con su propio ciclo de vida, o flujos de
  inspección con varias visitas: entonces la inspección merece su propio agregado.

## E4-ADR-011 — Generación idempotente garantizada por la base de datos

- **Estado:** aceptada · 2026-11-28 · Sebastián Brito
- **Contexto.** «Regenerar el mismo período no duplica trabajo» (CR-02-BR-02). Generan el supervisor, el
  coordinador y el worker (job periódico). Una consulta «¿ya existe?» puede pasar en dos transacciones a la vez,
  igual que la detección de duplicados de E2-ADR-003.
- **Alternativas.** Solo consulta previa en la aplicación (vulnerable a carreras); bloqueo exclusivo del plan
  durante la generación (serializa, pero no protege contra una inserción directa ni un segundo worker que no lo
  tome); clave de idempotencia por período (protege reintentos del mismo actor, no a dos actores distintos).
- **Decisión.** Índice único parcial `uq_work_order_plan_period (plan_id, period_key) WHERE origin = 'PREVENTIVE'`.
  La consulta previa queda como atajo. Si la inserción choca con el índice, el repositorio lo traduce a un error
  de negocio y el servicio responde **200 con la orden existente** (`generated: false`), nunca un error técnico
  ni una segunda orden. El plan se lee con `FOR SHARE`: las generaciones no se bloquean entre sí, pero una
  suspensión espera a que terminen. El worker llama al mismo servicio como actor de sistema.
- **Consecuencias.** La garantía vale entre procesos y frente a cualquier escritor. La respuesta de la API
  distingue 201 (creada) y 200 (ya existía). El worker deja de ser «solo entregas» (cambio a §5.2 de la E2).
- **Comprobación.** T-CR02-01: generación repetida por varios usuarios y por el worker, y **15 carreras** de
  tres generadores simultáneos (supervisor, coordinador y worker) con la transacción ganadora retenida 0,4 s: una
  sola orden y un solo 201 en cada carrera.
- **Reconsiderar si.** Se necesitan varias órdenes por período (por ejemplo, una por equipo).

## E4-ADR-012 — El correctivo nace en la misma transacción que la inspección fallida

- **Estado:** aceptada · 2026-11-28 · Sebastián Brito
- **Contexto.** «Si se detecta un defecto, generar trabajo correctivo relacionado» (CR-02-BR-04) y «la historia
  de la inspección no se reemplaza» (CR-02-BR-07). Si la inspección y el correctivo se guardan por separado, una
  falla entre ambos deja una inspección fallida sin correctivo, que nadie ve.
- **Alternativas.** Crear el correctivo en un job posterior del worker (consistencia eventual, más piezas);
  que el coordinador lo cree a mano tras revisar la inspección (depende de que alguien lo recuerde; es la
  pregunta 1 al cliente); crearlo en la misma transacción.
- **Decisión.** Una sola transacción: inspección (inmutable) + orden correctiva `CREATED` con
  `source_inspection_id` + auditoría de ambas + evento `CorrectiveWorkOrderCreated` en el outbox. El resultado
  lo calcula el sistema (FAILED si hay algún DEFECT); el técnico no lo declara. La inspección es de solo
  inserción: la base rechaza `UPDATE` y `DELETE` con un trigger, y una segunda inspección de la misma orden
  responde 409.
- **Consecuencias.** No hay estados intermedios inconsistentes. Si el cliente prefiere que el coordinador revise
  antes de crear el correctivo (SUP-01), basta con crear el correctivo en otro comando; el vínculo y la
  inmutabilidad no cambian.
- **Comprobación.** T-CR02-02 (fallo inyectado después de crear el correctivo: 0 filas cambiadas; caso exitoso
  con la cadena completa) y T-CR02-03 (segunda inspección → 409; `UPDATE` directo en la base → rechazado).
- **Reconsiderar si.** El cliente exige aprobación previa del correctivo o un correctivo por defecto.
