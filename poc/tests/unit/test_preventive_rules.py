"""CR-02: reglas puras del plan preventivo (períodos, lista de chequeo, inspección) y su tabla de transiciones."""

from datetime import UTC, date, datetime

import pytest

from backend.domain.enums import InspectionResult, PlanStatus, Urgency
from backend.domain.errors import ActionForbidden, InvalidStateTransition, ValidationFailed
from backend.domain.preventive import (
    PreventivePlan,
    evaluate_inspection,
    parse_checklist,
    parse_corrective_urgency,
    parse_frequency,
    parse_start,
    period_containing,
    resolve_period,
)
from backend.domain.transitions import PLAN_TRANSITIONS, WORK_ORDER_TRANSITIONS, Actor, plan_transition

REFS = ["poc/backend/domain/preventive.py", "poc/backend/domain/transitions.py:PLAN_TRANSITIONS"]
CHECKLIST = parse_checklist(["Filtros limpios", "Rejillas libres", "Drenaje sin fugas"])


def plan(status=PlanStatus.ACTIVE, start=date(2026, 10, 1), freq=3) -> PreventivePlan:
    return PreventivePlan("PM-1", "Plan", "CIE-L-101", "HVAC", freq, start, CHECKLIST, status, 1, "sup-01",
                          datetime(2026, 10, 1, tzinfo=UTC))


@pytest.mark.evidence("T-CR02-01", code_refs=REFS)
@pytest.mark.parametrize(("day", "key", "ends"), [
    (date(2026, 10, 1), "2026-10", date(2027, 1, 1)),
    (date(2026, 11, 28), "2026-10", date(2027, 1, 1)),
    (date(2026, 12, 31), "2026-10", date(2027, 1, 1)),
    (date(2027, 1, 1), "2027-01", date(2027, 4, 1)),
])
def test_quarterly_periods_are_stable(day, key, ends):
    p = period_containing(date(2026, 10, 1), 3, day)
    assert (p.key, p.ends_on) == (key, ends)
    assert p.due_at() == datetime(ends.year, ends.month, 1, tzinfo=UTC)


@pytest.mark.evidence("T-CR02-01", code_refs=REFS)
def test_period_resolution_rejects_misaligned_and_far_periods():
    today = date(2026, 11, 28)
    assert resolve_period(plan(), None, today).key == "2026-10"
    assert resolve_period(plan(), "2027-01", today).key == "2027-01"  # el siguiente sí
    with pytest.raises(ValidationFailed):
        resolve_period(plan(), "2026-11", today)  # no alineado con el trimestre
    with pytest.raises(ValidationFailed):
        resolve_period(plan(), "2027-04", today)  # demasiado lejano
    with pytest.raises(ValidationFailed):
        resolve_period(plan(), "2026-07", today)  # antes del inicio
    with pytest.raises(ValidationFailed):
        resolve_period(plan(), "otoño", today)


@pytest.mark.evidence("T-CR02-03", code_refs=REFS)
def test_inspection_result_is_computed_and_defects_need_notes_and_findings():
    ok = [{"itemId": i["itemId"], "answer": "OK"} for i in CHECKLIST]
    assert evaluate_inspection(CHECKLIST, ok, None).result == InspectionResult.PASSED
    failed = [*ok[:2], {"itemId": "CHK-3", "answer": "DEFECT", "note": "Gotea la bandeja"}]
    out = evaluate_inspection(CHECKLIST, failed, "Bandeja de condensado fisurada")
    assert (out.result, out.defects) == (InspectionResult.FAILED, ["CHK-3"])
    with pytest.raises(ValidationFailed):  # defecto sin nota
        evaluate_inspection(CHECKLIST, [*ok[:2], {"itemId": "CHK-3", "answer": "DEFECT"}], "x")
    with pytest.raises(ValidationFailed):  # falla sin hallazgos
        evaluate_inspection(CHECKLIST, failed, "  ")
    with pytest.raises(ValidationFailed):  # incompleta
        evaluate_inspection(CHECKLIST, ok[:2], None)
    with pytest.raises(ValidationFailed):  # ítem repetido
        evaluate_inspection(CHECKLIST, [*ok, ok[0]], None)
    with pytest.raises(ValidationFailed):  # ítem desconocido
        evaluate_inspection(CHECKLIST, [*ok, {"itemId": "CHK-9", "answer": "OK"}], None)
    with pytest.raises(ValidationFailed):  # nada aplicable
        evaluate_inspection(CHECKLIST, [{"itemId": i["itemId"], "answer": "NOT_APPLICABLE"} for i in CHECKLIST],
                            None)


@pytest.mark.evidence("T-CR02-04", code_refs=REFS)
def test_plan_transitions_and_suspension_blocks_generation():
    sup = {Actor.SUPERVISOR}
    with pytest.raises(ValidationFailed):  # suspender exige motivo
        plan_transition(PLAN_TRANSITIONS, "suspend", PlanStatus.ACTIVE, sup)
    t, _ = plan_transition(PLAN_TRANSITIONS, "suspend", PlanStatus.ACTIVE, sup, "Cierre del laboratorio")
    assert t.target == PlanStatus.SUSPENDED
    with pytest.raises(InvalidStateTransition):
        plan_transition(PLAN_TRANSITIONS, "generate", PlanStatus.SUSPENDED, sup)
    with pytest.raises(InvalidStateTransition):
        plan(PlanStatus.SUSPENDED).ensure_can_generate()
    with pytest.raises(ActionForbidden):  # el coordinador genera pero no suspende
        plan_transition(PLAN_TRANSITIONS, "suspend", PlanStatus.ACTIVE, {Actor.COORDINATOR}, "x")
    assert plan_transition(PLAN_TRANSITIONS, "generate", PlanStatus.ACTIVE, {Actor.SYSTEM})[1] == Actor.SYSTEM


@pytest.mark.evidence("T-CR02-05", code_refs=["poc/backend/domain/transitions.py:CONFIRMERS"])
def test_plan_supervisor_can_confirm_but_assignee_never_appears_as_confirmer():
    t = WORK_ORDER_TRANSITIONS["confirm"]
    assert Actor.PLAN_SUPERVISOR in t.actors and Actor.ASSIGNED_TECHNICIAN not in t.actors
    assert Actor.SUPERVISOR not in t.actors  # el supervisor confirma solo como responsable del trabajo planificado


def test_plan_field_parsing():
    assert parse_start("2026-10-17") == date(2026, 10, 1)
    assert parse_frequency("3") == 3
    assert parse_corrective_urgency(None) == Urgency.MEDIUM
    for bad in (0, 2, "x", None):
        with pytest.raises(ValidationFailed):
            parse_frequency(bad)
    with pytest.raises(ValidationFailed):
        parse_checklist([])
    with pytest.raises(ValidationFailed):
        parse_checklist(["ok"] * 31)
    assert [i["itemId"] for i in parse_checklist([{"text": "a"}, "b"])] == ["CHK-1", "CHK-2"]
