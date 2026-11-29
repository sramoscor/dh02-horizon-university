# Trazabilidad CR-02: regla → decisión → componente → implementación → prueba → evidencia

Rutas relativas a la raíz del repositorio. Los resultados están en [`poc/evidence/`](../../../poc/evidence/SUMMARY.md):
cada `T-*.yaml` indica el commit, el entorno, el comando, la fecha y lo observado.

| Regla | Decisión | Componente | Implementación (archivo · función) | Prueba | Qué comprueba |
|---|---|---|---|---|---|
| CR-02-BR-01 Plan recurrente sobre ubicación y categoría | E4-ADR-010 | Mantenimiento preventivo | `poc/backend/application/preventive.py` · `create_plan`; `poc/backend/domain/preventive.py` · `parse_checklist`, `parse_frequency`, `parse_start`; tabla `preventive_plan` | T-CR02-01, T-CR02-05 | El supervisor crea el plan; un técnico o un coordinador no |
| CR-02-BR-02 Plan + período → una orden | E4-ADR-011 | Mantenimiento preventivo + Persistencia | `preventive.py` · `generate`, `generate_due`; `poc/backend/infrastructure/sql.py` · `SqlWorkOrders.add` (traduce `uq_work_order_plan_period`); `0002_preventive_plans.py` | **T-CR02-01** | Regenerar responde 200 con la misma orden; 15 carreras supervisor + coordinador + worker → una orden y un 201 cada una |
| CR-02-BR-03 No completar sin lista ni hallazgos | E4-ADR-012 | Órdenes de Trabajo (se amplía) + dominio | `poc/backend/application/work_orders.py` · `WorkOrderService.complete`; `domain/preventive.py` · `evaluate_inspection` | **T-CR02-03**, unitarias | 422 al completar sin inspección, con lista incompleta o con defecto sin hallazgos |
| CR-02-BR-04 Inspección fallida → correctivo vinculado | E4-ADR-012 | Mantenimiento preventivo | `preventive.py` · `record_inspection`, `_create_corrective`; `work_orders.py` · `_lineage` | **T-CR02-02** | 201 con correctivo `CREATED` y `sourceInspectionId`; linaje en ambos sentidos; fallo inyectado → 0 filas |
| CR-02-BR-05 Suspender/modificar no borra; motivo y fecha | E2-ADR-007 (extendida) | Mantenimiento preventivo | `preventive.py` · `suspend`, `update_plan`; `domain/transitions.py` · `PLAN_TRANSITIONS`; copia `work_order.checklist` | **T-CR02-04** | Sin motivo → 422; la orden anterior sigue igual; la lista nueva solo llega a órdenes nuevas; historial con motivo y fecha |
| CR-02-BR-06 Plan suspendido no genera | E4-ADR-011 | Mantenimiento preventivo + worker | `domain/preventive.py` · `PreventivePlan.ensure_can_generate`; `preventive.py` · `generate` (`FOR SHARE`) | **T-CR02-04**, unitarias | 409 con el motivo; el worker tampoco genera |
| CR-02-BR-07 La inspección no se reemplaza | E4-ADR-012 | Persistencia | `sql.py` · `SqlPreventive.add_inspection`; `uq_inspection_work_order`; `trg_inspection_record_immutable` | **T-CR02-03** | Segunda inspección → 409; `UPDATE` directo en la base → rechazado |
| Permisos de planes y confirmación sin solicitante | E2-ADR-006 (refinada), E4-ADR-010 | Autorización | `poc/backend/application/authorization.py` · `plan_relations`, `can_read_plan`, `work_order_relations` (`PLAN_SUPERVISOR`) | **T-CR02-05** | Matriz por rol y campus; rol inactivo → 403; el ejecutor no confirma, el representante sí |
| Datos de la E3 se conservan | E4-ADR-010 | Migración | `poc/migrations/versions/0002_preventive_plans.py` | **T-CR02-06** | `downgrade 0001` → `upgrade head`: órdenes idénticas, mismos conteos, origen REACTIVE |
| Los reportes reactivos siguen | E2-ADR-003 (mantenida) | Triaje | `poc/backend/application/triage.py` · `decide` (sin cambios) | **T-CR02-07** + suite de la E3 | Una preventiva activa no bloquea una reactiva en la misma ranura; la segunda reactiva sigue dando 409 |
| Reglas de dependencias | E2-ADR-002 | Todo el backend | `poc/pyproject.toml` `[tool.importlinter]` | T-ARCH-01 | 5 de 5 contratos KEPT con el módulo nuevo |

## Flujo previo que se vuelve a probar (continuidad)

La suite completa de la Evaluación 3 se ejecuta sin cambios sobre el código de la E4. En particular T-FUN-01
(solicitud → triaje → orden → asignación → bloqueo → finalización → confirmación → cierre), T-CON-01 (100
carreras de triaje), T-TXN-01, T-INT-01/02, T-SEC-01…04 y T-AUD-01. La única prueba de la E3 que se modificó es
`tests/unit/test_transitions.py::test_confirmation_actors`, porque la decisión E4-ADR-010 agrega
`PLAN_SUPERVISOR` a los confirmadores a propósito; el resto de sus aserciones no cambió.
