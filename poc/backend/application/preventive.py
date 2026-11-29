"""PreventiveMaintenanceService — CR-02 (Evaluación 4; E4-ADR-010/011/012).

Coordina el flujo nuevo: plan → orden preventiva por período → inspección → orden correctiva vinculada.
No duplica la lógica de las órdenes: reutiliza la tabla de transiciones, la asignación, el SLA, la auditoría,
el outbox y la idempotencia que ya existían (E2-ADR-003/004/005/007). Lo que agrega es:

- la definición del plan y su ciclo de vida (activo / suspendido) con motivo y fecha (CR-02-BR-05/06);
- la generación de una orden por plan y período, garantizada por un índice único (CR-02-BR-02, E4-ADR-011);
- la inspección con lista de chequeo, inmutable (CR-02-BR-03/07);
- el correctivo vinculado, creado en la misma transacción que la inspección fallida (CR-02-BR-04, E4-ADR-012).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from backend.application.authorization import ROLE_FOR_ACTOR, SYSTEM_PRINCIPAL, AuthorizationService, Principal
from backend.application.commands import CommandContext, CommandResult, CommandRunner, emit_event, record_audit
from backend.application.ports import Clock, UnitOfWork, UnitOfWorkFactory
from backend.application.requests import COORDINATORS, SUPERVISORS, LocationService, _enum
from backend.application.work_orders import load_order_context, work_order_dto
from backend.domain.enums import (
    Category,
    InspectionResult,
    PlanStatus,
    Role,
    WorkOrderOrigin,
    WorkOrderStatus,
)
from backend.domain.errors import (
    ActionForbidden,
    DuplicateCandidateExists,
    InvalidStateTransition,
    ResourceNotFound,
    ValidationFailed,
)
from backend.domain.model import WorkOrder, check_version
from backend.domain.policies import SlaPolicy
from backend.domain.preventive import (
    PREVENTIVE_URGENCY,
    Period,
    PreventivePlan,
    corrective_discriminator,
    evaluate_inspection,
    parse_checklist,
    parse_corrective_urgency,
    parse_frequency,
    parse_start,
    parse_title,
    period_containing,
    preventive_discriminator,
    resolve_period,
)
from backend.domain.transitions import INSPECTION_STATES, INSPECTORS, PLAN_TRANSITIONS, Actor, plan_transition

WS = WorkOrderStatus


def plan_dto(plan: PreventivePlan, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "planId": plan.plan_id,
        "title": plan.title,
        "locationId": plan.location_id,
        "category": plan.category.value,
        "frequencyMonths": plan.frequency_months,
        "startsOn": plan.starts_on.isoformat(),
        "checklist": plan.checklist,
        "status": plan.status,
        "suspendedReason": plan.suspended_reason,
        "suspendedAt": plan.suspended_at.isoformat() if plan.suspended_at else None,
        "createdBy": plan.created_by,
        "createdAt": plan.created_at.isoformat(),
        "rowVersion": plan.row_version,
        "etag": plan.etag(),
        **(extra or {}),
    }


@dataclass(frozen=True)
class GenerationReport:
    generated: list[str]
    existing: list[str]
    skipped: list[str]


class PreventiveMaintenanceService:
    def __init__(self, uow_factory: UnitOfWorkFactory, runner: CommandRunner, clock: Clock,
                 authz: AuthorizationService, locations: LocationService) -> None:
        self._uow_factory = uow_factory
        self._runner = runner
        self._clock = clock
        self._authz = authz
        self._locations = locations
        self.sla_policy = SlaPolicy()

    # ------------------------------------------------------------------ plan

    def _plan_context(self, uow: UnitOfWork, principal: Principal, plan_id: str, for_update: bool,
                      for_share: bool = False):
        plan = uow.preventive.get_plan(plan_id, for_update=for_update, for_share=for_share)
        if plan is None:
            raise ResourceNotFound()
        loc = uow.locations.get(plan.location_id)
        return plan, loc, self._authz.plan_relations(principal, loc)

    def create_plan(self, ctx: CommandContext, data: dict[str, Any]) -> CommandResult:
        """CR-02-BR-01. Solo el supervisor con alcance sobre la ubicación define planes (SUP-02)."""
        title = parse_title(data.get("title"))
        category = _enum(Category, data.get("category"), "category")
        frequency = parse_frequency(data.get("frequencyMonths"))
        starts_on = parse_start(data.get("startsOn"))
        checklist = parse_checklist(data.get("checklist"))
        location_id = data.get("locationId") or ""

        def handler(uow: UnitOfWork) -> CommandResult:
            now = self._clock.now()
            loc = self._locations.ensure_valid(uow, location_id, now)
            if Actor.SUPERVISOR not in self._authz.plan_relations(ctx.principal, loc):
                raise ActionForbidden()
            plan = PreventivePlan(
                plan_id=uow.preventive.next_plan_id(), title=title, location_id=location_id, category=category,
                frequency_months=frequency, starts_on=starts_on, checklist=checklist, status=PlanStatus.ACTIVE,
                row_version=1, created_by=ctx.principal.subject_id, created_at=now,
            )
            uow.preventive.add_plan(plan)
            record_audit(uow, ctx, now, entity_type="PreventivePlan", entity_id=plan.plan_id,
                         action="PLAN_CREATED", actor_role=Role.SUPERVISOR, before=None,
                         after=plan.snapshot() | {"locationId": location_id, "category": category.value,
                                                  "frequencyMonths": frequency,
                                                  "startsOn": starts_on.isoformat()})
            return CommandResult(plan_dto(plan), created=True, etag=plan.etag(),
                                 location=f"/api/v1/preventive-plans/{plan.plan_id}")

        payload = {k: data.get(k) for k in ("title", "category", "frequencyMonths", "startsOn", "checklist",
                                              "locationId")}
        return self._runner.run(ctx, "preventive_plan.create", payload, handler)

    def _plan_command(self, ctx: CommandContext, operation: str, plan_id: str, command: str, payload: dict,
                      apply, reason: str | None = None, action: str | None = None) -> CommandResult:
        """Plantilla: autorizar → guarda de estado y versión → cambio → auditoría (E2-ADR-007 aplicado al plan)."""

        def handler(uow: UnitOfWork) -> CommandResult:
            now = self._clock.now()
            plan, loc, rel = self._plan_context(uow, ctx.principal, plan_id, for_update=True)
            transition, actor = plan_transition(PLAN_TRANSITIONS, command, plan.status, rel, reason)
            before = plan.bump(ctx.expected_version)
            plan.status = transition.target_for(plan.status)
            apply(plan, now)
            uow.preventive.save_plan(plan, now)
            record_audit(uow, ctx, now, entity_type="PreventivePlan", entity_id=plan.plan_id,
                         action=action or f"PLAN_{command.upper()}", actor_role=ROLE_FOR_ACTOR[actor],
                         before=before, after=plan.snapshot(), reason=reason)
            return CommandResult(plan_dto(plan), etag=plan.etag())

        return self._runner.run(ctx, operation, {"id": plan_id, **payload}, handler)

    def update_plan(self, ctx: CommandContext, plan_id: str, data: dict[str, Any]) -> CommandResult:
        """CR-02-BR-05: cambiar título o lista afecta solo a las órdenes que se generen después.

        Las órdenes ya generadas conservan su copia de la lista (`work_order.checklist`). La frecuencia y la
        ubicación no se cambian: eso es otro plan (SUP-08).
        """
        title = parse_title(data["title"]) if "title" in data else None
        checklist = parse_checklist(data["checklist"]) if "checklist" in data else None
        if title is None and checklist is None:
            raise ValidationFailed("Indique título o lista de chequeo.", fields={"title": "o checklist"})
        forbidden = {"frequencyMonths", "locationId", "category", "startsOn"} & set(data)
        if forbidden:
            raise ValidationFailed("La frecuencia, ubicación, categoría o inicio no se modifican: cree otro plan.",
                                   fields={f: "no modificable" for f in sorted(forbidden)})

        def apply(plan: PreventivePlan, now) -> None:
            if title is not None:
                plan.title = title
            if checklist is not None:
                plan.checklist = checklist

        return self._plan_command(ctx, "preventive_plan.update", plan_id, "update",
                                  {"title": title, "checklist": checklist}, apply, action="PLAN_UPDATED")

    def suspend(self, ctx: CommandContext, plan_id: str, reason: str | None) -> CommandResult:
        """CR-02-BR-05/06: exige motivo, registra fecha y no toca órdenes anteriores (ni las cancela)."""

        def apply(plan: PreventivePlan, now) -> None:
            plan.suspended_reason = reason.strip()[:2000]
            plan.suspended_at = now

        return self._plan_command(ctx, "preventive_plan.suspend", plan_id, "suspend", {"reason": reason}, apply,
                                  reason=reason, action="PLAN_SUSPENDED")

    def resume(self, ctx: CommandContext, plan_id: str) -> CommandResult:
        def apply(plan: PreventivePlan, now) -> None:
            plan.suspended_reason = None
            plan.suspended_at = None

        return self._plan_command(ctx, "preventive_plan.resume", plan_id, "resume", {}, apply,
                                  action="PLAN_RESUMED")

    # ------------------------------------------------------------------ generación

    def generate(self, ctx: CommandContext, plan_id: str, period_key: str | None) -> CommandResult:
        """CR-02-BR-02: plan + período → como máximo una orden. Repetir devuelve la existente (200, sin cambios).

        La consulta previa es solo un atajo: dos generaciones simultáneas (supervisor y worker) pueden pasarla a
        la vez; el índice único `uq_work_order_plan_period` decide y el perdedor recibe la orden ganadora
        (E4-ADR-011, mismo principio que E2-ADR-003).
        """

        def handler(uow: UnitOfWork) -> CommandResult:
            now = self._clock.now()
            # FOR SHARE: generaciones concurrentes no se bloquean entre sí (las ordena el índice único), pero
            # una suspensión espera y una generación posterior a la suspensión la ve (R-CR02-7).
            plan, loc, rel = self._plan_context(uow, ctx.principal, plan_id, for_update=False, for_share=True)
            if not rel & PLAN_TRANSITIONS["generate"].actors:
                raise ActionForbidden()
            plan.ensure_can_generate()  # CR-02-BR-06, con el motivo de la suspensión
            _, actor = plan_transition(PLAN_TRANSITIONS, "generate", plan.status, rel)
            period = resolve_period(plan, period_key, now.date())
            existing = uow.work_orders.by_plan_period(plan.plan_id, period.key)
            if existing is not None:
                return self._already(existing, plan, period)
            rules = uow.policies.active()
            wo = WorkOrder(
                work_order_id=uow.work_orders.next_id(), request_id=None, triage_id=None,
                location_id=plan.location_id, category=plan.category,
                discriminator=preventive_discriminator(plan.plan_id, period.key), urgency=PREVENTIVE_URGENCY,
                safety_flag=False, status=WS.CREATED, due_at=period.due_at(), policy_version=rules.version,
                row_version=1, created_at=now, origin=WorkOrderOrigin.PREVENTIVE, plan_id=plan.plan_id,
                period_key=period.key, checklist=plan.checklist,
            )
            try:
                uow.work_orders.add(wo)
            except DuplicateCandidateExists:
                winner = uow.work_orders.by_plan_period(plan.plan_id, period.key)
                if winner is None:  # la colisión fue con otra orden activa de la ranura: no es este caso
                    raise
                return self._already(winner, plan, period)
            uow.faults.checkpoint("after_preventive_order")
            record_audit(uow, ctx, now, entity_type="WorkOrder", entity_id=wo.work_order_id,
                         action="WORK_ORDER_CREATED", actor_role=ROLE_FOR_ACTOR[actor], before=None,
                         after=wo.snapshot() | {"origin": wo.origin, "planId": plan.plan_id,
                                                "periodKey": period.key, "policyVersion": rules.version})
            record_audit(uow, ctx, now, entity_type="PreventivePlan", entity_id=plan.plan_id,
                         action="PLAN_PERIOD_GENERATED", actor_role=ROLE_FOR_ACTOR[actor], before=None,
                         after={"periodKey": period.key, "workOrderId": wo.work_order_id})
            emit_event(uow, ctx, now, event_type="PreventiveWorkOrderGenerated", aggregate_type="WorkOrder",
                       aggregate_id=wo.work_order_id, aggregate_version=wo.row_version, request_id=None,
                       payload={"status": wo.status, "planId": plan.plan_id, "periodKey": period.key},
                       recipients=[COORDINATORS])
            return CommandResult({"generated": True, "period": period.to_dict(), "planId": plan.plan_id,
                                  "workOrder": work_order_dto(wo)}, created=True, etag=wo.etag(),
                                 location=f"/api/v1/work-orders/{wo.work_order_id}")

        return self._runner.run(ctx, "preventive_plan.generate", {"id": plan_id, "periodKey": period_key}, handler)

    @staticmethod
    def _already(existing: WorkOrder, plan: PreventivePlan, period: Period) -> CommandResult:
        return CommandResult({"generated": False, "period": period.to_dict(), "planId": plan.plan_id,
                              "workOrder": work_order_dto(existing),
                              "detail": "Ese período ya tiene su orden preventiva; no se generó otra."},
                             etag=existing.etag())

    def generate_due(self, correlation_id: str) -> GenerationReport:
        """Job del worker: genera el período vigente de cada plan activo como actor de sistema (E4-ADR-011)."""
        with self._uow_factory() as uow:
            plans = uow.preventive.list_plans(PlanStatus.ACTIVE)
        today = self._clock.now().date()
        generated, existing, skipped = [], [], []
        for plan in plans:
            if today < plan.starts_on:
                skipped.append(plan.plan_id)
                continue
            period = period_containing(plan.starts_on, plan.frequency_months, today)
            with self._uow_factory() as uow:
                found = uow.work_orders.by_plan_period(plan.plan_id, period.key)
            if found is not None:
                existing.append(found.work_order_id)
                continue
            ctx = CommandContext(SYSTEM_PRINCIPAL, f"system:pm-generate:{plan.plan_id}:{period.key}",
                                 correlation_id)
            try:
                body = self.generate(ctx, plan.plan_id, period.key).body
            except InvalidStateTransition:  # suspendido entre la lectura y la generación
                skipped.append(plan.plan_id)
                continue
            (generated if body["generated"] else existing).append(body["workOrder"]["workOrderId"])
        return GenerationReport(generated, existing, skipped)

    # ------------------------------------------------------------------ inspección

    def record_inspection(self, ctx: CommandContext, work_order_id: str, data: dict[str, Any]) -> CommandResult:
        """CR-02-BR-03/04/07 (V-SEQ-05): inspección inmutable y, si falla, correctivo vinculado en la misma
        transacción. Si algo falla antes del commit, no queda ni la inspección ni el correctivo (T-CR02-02)."""
        urgency = parse_corrective_urgency(data.get("correctiveUrgency"))

        def handler(uow: UnitOfWork) -> CommandResult:
            now = self._clock.now()
            oc = load_order_context(uow, self._authz, ctx.principal, work_order_id, for_update=True)
            granted = sorted(oc.relations & INSPECTORS, key=list(Actor).index)
            if not granted:
                raise ActionForbidden()
            if oc.wo.origin != WorkOrderOrigin.PREVENTIVE:
                raise InvalidStateTransition("Solo las órdenes preventivas llevan inspección.",
                                             origin=str(oc.wo.origin))
            if oc.wo.status not in INSPECTION_STATES:
                raise InvalidStateTransition(f"La inspección se registra con la orden en progreso, no en "
                                             f"{oc.wo.status}.", currentState=oc.wo.status)
            check_version(oc.wo.row_version, ctx.expected_version)
            outcome = evaluate_inspection(oc.wo.checklist or [], data.get("answers"), data.get("findings"))
            inspection_id = uow.preventive.next_inspection_id()
            uow.preventive.add_inspection({
                "inspection_id": inspection_id, "work_order_id": oc.wo.work_order_id, "plan_id": oc.wo.plan_id,
                "inspector_id": ctx.principal.subject_id, "result": outcome.result.value,
                "answers": outcome.answers, "findings": outcome.findings, "recorded_at": now,
                "correlation_id": ctx.correlation_id,
            })
            role = ROLE_FOR_ACTOR[granted[0]]
            record_audit(uow, ctx, now, entity_type="WorkOrder", entity_id=oc.wo.work_order_id,
                         action="INSPECTION_RECORDED", actor_role=role, before=None,
                         after={"inspectionId": inspection_id, "result": outcome.result.value,
                                "defects": outcome.defects, "planId": oc.wo.plan_id,
                                "periodKey": oc.wo.period_key})
            uow.faults.checkpoint("after_inspection")
            body: dict[str, Any] = {"inspectionId": inspection_id, "workOrderId": oc.wo.work_order_id,
                                    "planId": oc.wo.plan_id, "result": outcome.result.value,
                                    "defects": outcome.defects, "answers": outcome.answers,
                                    "findings": outcome.findings, "correctiveWorkOrder": None}
            if outcome.result == InspectionResult.FAILED:
                body["correctiveWorkOrder"] = work_order_dto(
                    self._create_corrective(uow, ctx, now, oc.wo, inspection_id, outcome.defects, urgency, role))
            return CommandResult(body, created=True, location=f"/api/v1/work-orders/{oc.wo.work_order_id}")

        payload = {"id": work_order_id, **{k: data.get(k) for k in ("answers", "findings", "correctiveUrgency")}}
        return self._runner.run(ctx, "work_order.inspection", payload, handler)

    def _create_corrective(self, uow: UnitOfWork, ctx: CommandContext, now, preventive: WorkOrder,
                           inspection_id: str, defects: list[str], urgency, role) -> WorkOrder:
        """CR-02-BR-04 (E4-ADR-012): la orden correctiva nace en CREATED; la asigna el coordinador como siempre."""
        rules = uow.policies.active()
        wo = WorkOrder(
            work_order_id=uow.work_orders.next_id(), request_id=None, triage_id=None,
            location_id=preventive.location_id, category=preventive.category,
            discriminator=corrective_discriminator(inspection_id), urgency=urgency, safety_flag=False,
            status=WS.CREATED, due_at=self.sla_policy.due_at(rules, now, urgency, preventive.category),
            policy_version=rules.version, row_version=1, created_at=now, origin=WorkOrderOrigin.CORRECTIVE,
            source_inspection_id=inspection_id,
        )
        uow.work_orders.add(wo)
        uow.faults.checkpoint("after_corrective")
        record_audit(uow, ctx, now, entity_type="WorkOrder", entity_id=wo.work_order_id,
                     action="WORK_ORDER_CREATED", actor_role=role, before=None,
                     after=wo.snapshot() | {"origin": wo.origin, "sourceInspectionId": inspection_id,
                                            "preventiveWorkOrderId": preventive.work_order_id,
                                            "planId": preventive.plan_id, "defects": defects,
                                            "policyVersion": rules.version})
        emit_event(uow, ctx, now, event_type="CorrectiveWorkOrderCreated", aggregate_type="WorkOrder",
                   aggregate_id=wo.work_order_id, aggregate_version=wo.row_version, request_id=None,
                   payload={"status": wo.status, "sourceInspectionId": inspection_id,
                            "preventiveWorkOrderId": preventive.work_order_id},
                   recipients=[COORDINATORS, SUPERVISORS])
        return wo

    # ------------------------------------------------------------------ lecturas

    def list_plans(self, principal: Principal) -> list[dict[str, Any]]:
        """Vista del supervisor: estado, período vigente, vencimientos y último resultado (CR-02)."""
        with self._uow_factory() as uow:
            now = self._clock.now()
            result = []
            for plan in uow.preventive.list_plans():
                loc = uow.locations.get(plan.location_id)
                if not self._authz.can_read_plan(principal, loc):
                    continue
                orders = uow.work_orders.for_plan(plan.plan_id)
                result.append(plan_dto(plan, self._summary(uow, plan, orders, now) |
                                       {"locationName": loc.display_name, "campus": loc.campus}))
            return result

    def get_plan(self, principal: Principal, plan_id: str) -> dict[str, Any]:
        with self._uow_factory() as uow:
            now = self._clock.now()
            plan = uow.preventive.get_plan(plan_id)
            if plan is None:
                raise ResourceNotFound()
            loc = uow.locations.get(plan.location_id)
            if not self._authz.can_read_plan(principal, loc):
                raise ActionForbidden()
            orders = uow.work_orders.for_plan(plan.plan_id)
            periods = []
            for wo in orders:
                inspection = uow.preventive.inspection_for(wo.work_order_id)
                corrective = (uow.work_orders.by_source_inspection(inspection["inspectionId"])
                              if inspection else None)
                periods.append({
                    "periodKey": wo.period_key, "workOrderId": wo.work_order_id, "status": wo.status,
                    "assigneeId": wo.assignee_id, "dueAt": wo.due_at.isoformat(),
                    "overdue": wo.due_at < now and wo.status in {s.value for s in WS} - {
                        WS.CLOSED, WS.ADMIN_CLOSED, WS.CANCELLED},
                    "inspectionId": inspection["inspectionId"] if inspection else None,
                    "result": inspection["result"] if inspection else None,
                    "findings": inspection["findings"] if inspection else None,
                    "correctiveWorkOrderId": corrective.work_order_id if corrective else None,
                    "correctiveStatus": corrective.status if corrective else None,
                })
            history = uow.audit.for_entities([plan.plan_id])
            return plan_dto(plan, self._summary(uow, plan, orders, now) | {
                "locationName": loc.display_name, "campus": loc.campus, "periods": periods, "history": history,
                "yourRelations": sorted(r.value for r in self._authz.plan_relations(principal, loc)),
            })

    @staticmethod
    def _summary(uow: UnitOfWork, plan: PreventivePlan, orders: list[WorkOrder], now) -> dict[str, Any]:
        current = (period_containing(plan.starts_on, plan.frequency_months, now.date())
                   if now.date() >= plan.starts_on else None)
        last = orders[0] if orders else None
        last_inspection = uow.preventive.inspection_for(last.work_order_id) if last else None
        terminal = {WS.CLOSED, WS.ADMIN_CLOSED, WS.CANCELLED}
        return {
            "currentPeriod": current.to_dict() if current else None,
            "currentPeriodGenerated": bool(current and any(o.period_key == current.key for o in orders)),
            "ordersGenerated": len(orders),
            "overdueOrders": sum(1 for o in orders if o.due_at < now and o.status not in terminal),
            "lastWorkOrderId": last.work_order_id if last else None,
            "lastResult": last_inspection["result"] if last_inspection else None,
        }
