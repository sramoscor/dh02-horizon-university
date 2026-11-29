"""CR-02 (Evaluación 4): planes preventivos, inspección y correctivo vinculado, contra la API y PostgreSQL reales.

Cada prueba está vinculada a un ID del catálogo de la Evaluación 4 (docs/evaluation-4/trazabilidad.md):
T-CR02-01 generación sin duplicados · T-CR02-02 inspección fallida → correctivo vinculado · T-CR02-03 no
completar sin inspección e inspección inmutable · T-CR02-04 suspensión y modificación conservan la historia ·
T-CR02-05 permisos · T-CR02-06 adaptación de datos de la Evaluación 3 · T-CR02-07 regresión del flujo reactivo.
"""

import subprocess
import sys
import threading

import pytest
from sqlalchemy import text

from backend.application.authorization import SYSTEM_PRINCIPAL
from backend.application.commands import CommandContext
from tests.conftest import DATABASE_URL_TEST, POC, DelayAt, FailAt, counts, insert_request, rows, scalar

pytestmark = pytest.mark.db
SVC = "poc/backend/application/preventive.py:PreventiveMaintenanceService"
PLAN = "PM-501"  # trimestral, HVAC, CIE-L-101 (fixtures/seed.json)


def generate(user, plan=PLAN, period=None, key=None):
    return user.post(f"/preventive-plans/{plan}/generations", {"periodKey": period} if period else {}, key=key)


def preventive_in_progress(api, plan=PLAN):
    """Genera el período vigente, lo asigna por la política existente y el técnico lo inicia."""
    sup, coord = api.login("sup-01"), api.login("coord-03")
    r = generate(sup, plan)
    assert r.status_code == 201, r.text
    wo = r.json()["workOrder"]["workOrderId"]
    a = coord.post(f"/work-orders/{wo}/assignments", {}, if_match=coord.wo_etag(wo))
    assert a.status_code == 200, a.text
    tech = api.login(a.json()["assigneeId"])
    s = tech.post(f"/work-orders/{wo}/start", if_match=tech.wo_etag(wo))
    assert s.status_code == 200, s.text
    return sup, coord, tech, wo


def answers(order_json, defect: str | None = None):
    return [{"itemId": i["itemId"], "answer": "DEFECT" if i["itemId"] == defect else "OK",
             "note": "Bandeja de condensado fisurada, gotea sobre el piso" if i["itemId"] == defect else None}
            for i in order_json["checklist"]]


# --------------------------------------------------------------------------- T-CR02-01


@pytest.mark.evidence("T-CR02-01", code_refs=[f"{SVC}.generate",
                                              "poc/backend/infrastructure/sql.py:SqlWorkOrders.add",
                                              "poc/migrations/versions/0002_preventive_plans.py"],
                      related={"rules": ["CR-02-BR-01", "CR-02-BR-02"], "decisions": ["E4-ADR-011"]},
                      expected="Plan + período → una orden; regenerar devuelve la misma sin crear nada")
def test_generate_period_once_and_regenerate_without_duplicates(api, fresh_db, evidence):
    sup, coord = api.login("sup-01"), api.login("coord-03")
    first = generate(sup)
    assert first.status_code == 201, first.text
    body = first.json()
    wo = body["workOrder"]
    assert body["generated"] is True
    assert (wo["origin"], wo["planId"], wo["status"], wo["requestId"]) == ("PREVENTIVE", PLAN, "CREATED", None)
    assert wo["dueAt"].startswith(body["period"]["endsOn"])  # vence al terminar el período (SUP-05)
    before = counts(fresh_db)
    again_same_user = generate(sup)
    again_other_user = generate(coord)  # el coordinador con alcance también puede generar
    assert again_same_user.status_code == again_other_user.status_code == 200
    assert again_same_user.json()["generated"] is again_other_user.json()["generated"] is False
    assert {again_same_user.json()["workOrder"]["workOrderId"],
            again_other_user.json()["workOrder"]["workOrderId"]} == {wo["workOrderId"]}
    after = counts(fresh_db)
    assert after["work_order"] == before["work_order"] and after["audit_event"] == before["audit_event"]
    n = scalar(fresh_db, "SELECT count(*) FROM work_order WHERE plan_id = :p", p=PLAN)
    assert n == 1
    worker = api.container.services.preventive.generate_due("corr-test-worker")
    assert wo["workOrderId"] in worker.existing and not any(
        g for g in worker.generated if g == wo["workOrderId"])
    assert scalar(fresh_db, "SELECT count(*) FROM work_order WHERE plan_id = :p", p=PLAN) == 1
    history = sup.get(f"/preventive-plans/{PLAN}").json()["history"]
    assert [h["action"] for h in history].count("PLAN_PERIOD_GENERATED") == 1
    evidence.observe("generacion", {"primera": 201, "repetida_mismo_usuario": 200, "repetida_coordinador": 200,
                                    "worker_existentes": worker.existing, "ordenes_del_plan_en_periodo": n,
                                    "periodo": body["period"]})


@pytest.mark.evidence("T-CR02-01", code_refs=[f"{SVC}.generate", f"{SVC}.generate_due"],
                      related={"rules": ["CR-02-BR-02"], "decisions": ["E4-ADR-011", "E2-ADR-003"]},
                      expected="Supervisor, coordinador y worker generan a la vez: una sola orden por período")
def test_concurrent_generation_by_people_and_worker_creates_one_order(app_factory, fresh_db, evidence):
    # La transacción ganadora se retiene tras insertar: las otras ya pasaron la consulta previa y chocan con el
    # índice único (no con la consulta). Así se prueba la garantía de la base de datos, no la suerte.
    api = app_factory(faults=DelayAt("after_preventive_order", 0.4))
    sup, coord = api.login("sup-01"), api.login("coord-04")
    trials, outcomes = 15, []
    for i in range(trials):
        plan = sup.post("/preventive-plans", {"title": f"Plan de carrera {i}", "locationId": "CIE-L-101",
                                              "category": "GENERAL", "frequencyMonths": 1,
                                              "startsOn": "2026-01-01", "checklist": ["Revisión general"]})
        assert plan.status_code == 201, plan.text
        pid = plan.json()["planId"]
        barrier, results = threading.Barrier(3), {}

        def run(name, fn, barrier=barrier, results=results):
            barrier.wait()
            results[name] = fn()

        threads = [
            threading.Thread(target=run, args=("sup", lambda pid=pid: generate(sup, pid))),
            threading.Thread(target=run, args=("coord", lambda pid=pid: generate(coord, pid))),
            threading.Thread(target=run, args=("worker", lambda pid=pid: api.container.services.preventive.generate(
                CommandContext(SYSTEM_PRINCIPAL, f"system:test:{pid}", "corr-race"), pid, None).body)),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        ids = {results["sup"].json()["workOrder"]["workOrderId"], results["coord"].json()["workOrder"]["workOrderId"],
               results["worker"]["workOrder"]["workOrderId"]}
        created = [results["sup"].status_code == 201, results["coord"].status_code == 201,
                   results["worker"]["generated"]]
        stored = scalar(fresh_db, "SELECT count(*) FROM work_order WHERE plan_id = :p", p=pid)
        outcomes.append({"ids": len(ids), "creadas": sum(created), "en_bd": stored})
        assert len(ids) == 1 and sum(created) == 1 and stored == 1, (i, results)
    evidence.observe("carreras", {"ensayos": trials, "una_orden_por_periodo": sum(o["en_bd"] == 1 for o in outcomes),
                                  "un_solo_201": sum(o["creadas"] == 1 for o in outcomes)})
    evidence.limit("Tres generadores por ensayo (supervisor, coordinador y worker en proceso) con retención de 0,4 s.")


# --------------------------------------------------------------------------- T-CR02-02


@pytest.mark.evidence("T-CR02-02", code_refs=[f"{SVC}.record_inspection", f"{SVC}._create_corrective",
                                              "poc/backend/application/work_orders.py:WorkOrderService._lineage"],
                      related={"rules": ["CR-02-BR-03", "CR-02-BR-04"], "decisions": ["E4-ADR-010", "E4-ADR-012"]},
                      expected="Inspección fallida → orden correctiva CREATED vinculada; trazable en ambos sentidos")
def test_failed_inspection_creates_linked_corrective_order(api, fresh_db, evidence):
    sup, coord, tech, wo = preventive_in_progress(api)
    order = tech.get(f"/work-orders/{wo}").json()
    r = tech.post(f"/work-orders/{wo}/inspections",
                  {"answers": answers(order, defect="CHK-4"), "findings": "Bandeja de condensado fisurada",
                   "correctiveUrgency": "HIGH"}, if_match=order["etag"])
    assert r.status_code == 201, r.text
    ins = r.json()
    corrective = ins["correctiveWorkOrder"]
    assert (ins["result"], ins["defects"]) == ("FAILED", ["CHK-4"])
    assert (corrective["origin"], corrective["status"], corrective["sourceInspectionId"], corrective["urgency"]) == \
        ("CORRECTIVE", "CREATED", ins["inspectionId"], "HIGH")
    cid = corrective["workOrderId"]
    # Trazabilidad en ambos sentidos: plan → preventiva → inspección → correctiva.
    down = coord.get(f"/work-orders/{wo}").json()["lineage"]
    up = coord.get(f"/work-orders/{cid}").json()["lineage"]
    assert down["correctiveWorkOrderId"] == cid and up["preventiveWorkOrderId"] == wo
    assert up["planId"] == down["planId"] == PLAN and up["inspection"]["inspectionId"] == ins["inspectionId"]
    # El correctivo sigue el flujo de siempre: el coordinador lo asigna por la política existente.
    a = coord.post(f"/work-orders/{cid}/assignments", {}, if_match=coord.wo_etag(cid))
    assert a.status_code == 200 and a.json()["status"] == "ASSIGNED", a.text
    # La preventiva se completa (ya tiene inspección) y la confirma el supervisor responsable.
    done = tech.post(f"/work-orders/{wo}/completions", if_match=tech.wo_etag(wo))
    assert done.status_code == 200 and done.json()["status"] == "PENDING_CONFIRMATION", done.text
    closed = sup.post(f"/work-orders/{wo}/confirmations", {"outcome": "CONFIRMED"}, if_match=sup.wo_etag(wo))
    assert closed.status_code == 200 and closed.json()["status"] == "CLOSED", closed.text
    plan_view = sup.get(f"/preventive-plans/{PLAN}").json()
    period = next(p for p in plan_view["periods"] if p["workOrderId"] == wo)
    assert (period["result"], period["correctiveWorkOrderId"], period["correctiveStatus"]) == ("FAILED", cid,
                                                                                               "ASSIGNED")
    actions = [h["action"] for h in sup.get(f"/work-orders/{wo}/history").json()]
    for expected in ("PLAN_PERIOD_GENERATED", "WORK_ORDER_CREATED", "INSPECTION_RECORDED", "WORK_ORDER_CONFIRMED"):
        assert expected in actions
    events = rows(fresh_db, "SELECT event_type, recipient_ref FROM outbox_event WHERE aggregate_id = :c", c=cid)
    assert {e["event_type"] for e in events} >= {"CorrectiveWorkOrderCreated"}
    evidence.observe("cadena", {"plan": PLAN, "preventiva": wo, "inspeccion": ins["inspectionId"],
                                "resultado": ins["result"], "correctiva": cid, "estado_correctiva": "ASSIGNED",
                                "preventiva_final": "CLOSED (confirmada por sup-01 como PLAN_SUPERVISOR)",
                                "historial": actions})


@pytest.mark.evidence("T-CR02-02", code_refs=[f"{SVC}.record_inspection"],
                      related={"rules": ["CR-02-BR-04"], "decisions": ["E4-ADR-012", "E2-ADR-007"]},
                      expected="Un fallo antes del commit no deja inspección ni correctivo a medias")
def test_inspection_and_corrective_are_atomic(app_factory, fresh_db, evidence):
    api = app_factory()
    _, _, tech, wo = preventive_in_progress(api)
    order = tech.get(f"/work-orders/{wo}").json()
    broken = app_factory(faults=FailAt("after_corrective")).login(tech.subject)
    before = counts(fresh_db)
    r = broken.post(f"/work-orders/{wo}/inspections", {"answers": answers(order, defect="CHK-1"),
                                                       "findings": "Filtro roto"}, if_match=order["etag"])
    assert r.status_code == 500
    assert counts(fresh_db) == before
    ok = tech.post(f"/work-orders/{wo}/inspections", {"answers": answers(order), "findings": None},
                   if_match=order["etag"])
    assert ok.status_code == 201 and ok.json()["result"] == "PASSED" and ok.json()["correctiveWorkOrder"] is None
    assert scalar(fresh_db, "SELECT count(*) FROM work_order WHERE origin = 'CORRECTIVE'") == 0
    evidence.observe("atomicidad", {"fallo_inyectado": "after_corrective", "filas_cambiadas": 0,
                                    "inspeccion_aprobada_sin_correctivo": True})


# --------------------------------------------------------------------------- T-CR02-03


@pytest.mark.evidence("T-CR02-03", code_refs=["poc/backend/application/work_orders.py:WorkOrderService.complete",
                                              f"{SVC}.record_inspection",
                                              "poc/migrations/versions/0002_preventive_plans.py"],
                      related={"rules": ["CR-02-BR-03", "CR-02-BR-07"]},
                      expected="Sin inspección no se completa; la inspección no se reemplaza ni se edita")
def test_preventive_order_needs_inspection_and_inspection_is_immutable(api, fresh_db, evidence):
    sup, coord, tech, wo = preventive_in_progress(api)
    early = tech.post(f"/work-orders/{wo}/completions", if_match=tech.wo_etag(wo))
    assert early.status_code == 422 and early.json()["fields"] == {"inspection": "obligatoria"}
    order = tech.get(f"/work-orders/{wo}").json()
    incomplete = tech.post(f"/work-orders/{wo}/inspections", {"answers": answers(order)[:2]}, if_match=order["etag"])
    assert incomplete.status_code == 422
    no_findings = tech.post(f"/work-orders/{wo}/inspections", {"answers": answers(order, defect="CHK-2")},
                            if_match=order["etag"])
    assert no_findings.status_code == 422 and no_findings.json()["fields"] == {"findings": "obligatorio"}
    other_tech = api.login("TECH-014")
    stranger = other_tech.post(f"/work-orders/{wo}/inspections", {"answers": answers(order)}, if_match=order["etag"])
    assert stranger.status_code == 403
    first = tech.post(f"/work-orders/{wo}/inspections", {"answers": answers(order)}, if_match=order["etag"])
    assert first.status_code == 201, first.text
    second = tech.post(f"/work-orders/{wo}/inspections", {"answers": answers(order, defect="CHK-1"),
                                                          "findings": "otro resultado"}, if_match=order["etag"])
    assert second.status_code == 409 and second.json()["code"] == "INVALID_STATE_TRANSITION"
    with pytest.raises(Exception, match="no se modifica"), fresh_db.begin() as c:
        c.execute(text("UPDATE inspection_record SET result = 'FAILED' WHERE work_order_id = :w"), {"w": wo})
    assert scalar(fresh_db, "SELECT result FROM inspection_record WHERE work_order_id = :w", w=wo) == "PASSED"
    tech14 = api.login("TECH-014")  # WO-3000 (reactiva, semilla) es de TECH-014
    not_preventive = tech14.post("/work-orders/WO-3000/inspections", {"answers": []},
                                 if_match=tech14.wo_etag("WO-3000"))
    assert not_preventive.status_code == 409
    evidence.observe("reglas", {"completar_sin_inspeccion": 422, "lista_incompleta": 422,
                                "defecto_sin_hallazgos": 422, "tecnico_no_asignado": 403,
                                "segunda_inspeccion": 409, "update_directo_en_bd": "rechazado por trigger",
                                "inspeccion_en_orden_reactiva": 409})


# --------------------------------------------------------------------------- T-CR02-04


@pytest.mark.evidence("T-CR02-04", code_refs=[f"{SVC}.suspend", f"{SVC}.resume", f"{SVC}.update_plan"],
                      related={"rules": ["CR-02-BR-05", "CR-02-BR-06"]},
                      expected="Suspender exige motivo y fecha, bloquea nuevas órdenes y conserva las anteriores")
def test_suspend_and_modify_plan_keep_previous_orders(api, fresh_db, evidence):
    sup, coord = api.login("sup-01"), api.login("coord-03")
    plan_id = "PM-502"  # mensual: permite generar el período vigente y el siguiente
    current = generate(sup, plan_id)
    assert current.status_code == 201, current.text
    old_wo = current.json()["workOrder"]["workOrderId"]
    old_checklist = sup.get(f"/work-orders/{old_wo}").json()["checklist"]
    etag = sup.get(f"/preventive-plans/{plan_id}").json()["etag"]
    no_reason = sup.post(f"/preventive-plans/{plan_id}/suspensions", {}, if_match=etag)
    assert no_reason.status_code == 422
    coord_try = coord.post(f"/preventive-plans/{plan_id}/suspensions", {"reason": "x"}, if_match=etag)
    assert coord_try.status_code == 403
    s = sup.post(f"/preventive-plans/{plan_id}/suspensions", {"reason": "Laboratorio cerrado por remodelación"},
                 if_match=etag)
    assert s.status_code == 200 and s.json()["status"] == "SUSPENDED" and s.json()["suspendedAt"], s.text
    blocked = generate(sup, plan_id, period=current.json()["period"]["endsOn"][:7])
    assert blocked.status_code == 409 and blocked.json()["code"] == "INVALID_STATE_TRANSITION"
    assert blocked.json()["suspendedReason"] == "Laboratorio cerrado por remodelación"
    worker = api.container.services.preventive.generate_due("corr-test-worker")
    assert all(g != plan_id for g in worker.generated)
    assert scalar(fresh_db, "SELECT count(*) FROM work_order WHERE plan_id = :p", p=plan_id) == 1
    kept = sup.get(f"/work-orders/{old_wo}").json()
    assert kept["status"] == "CREATED"  # la orden anterior no se borra ni se cancela
    r = sup.post(f"/preventive-plans/{plan_id}/resumptions", if_match=s.json()["etag"])
    assert r.status_code == 200 and r.json()["status"] == "ACTIVE" and r.json()["suspendedReason"] is None
    changed = sup.post(f"/preventive-plans/{plan_id}/revisions",
                       {"checklist": ["Lavaojos con flujo adecuado", "Ducha de emergencia operativa"]},
                       if_match=r.json()["etag"])
    assert changed.status_code == 200, changed.text
    freq = sup.post(f"/preventive-plans/{plan_id}/revisions", {"frequencyMonths": 3},
                    if_match=changed.json()["etag"])
    assert freq.status_code == 422
    nxt = generate(sup, plan_id, period=current.json()["period"]["endsOn"][:7])
    assert nxt.status_code == 201, nxt.text
    new_wo = nxt.json()["workOrder"]["workOrderId"]
    assert [i["text"] for i in sup.get(f"/work-orders/{new_wo}").json()["checklist"]] == \
        ["Lavaojos con flujo adecuado", "Ducha de emergencia operativa"]
    assert sup.get(f"/work-orders/{old_wo}").json()["checklist"] == old_checklist  # la copia anterior no cambia
    history = sup.get(f"/preventive-plans/{plan_id}").json()["history"]
    suspension = next(h for h in history if h["action"] == "PLAN_SUSPENDED")
    assert suspension["reason"] == "Laboratorio cerrado por remodelación" and suspension["occurredAt"]
    assert [h["action"] for h in history].count("PLAN_PERIOD_GENERATED") == 2
    evidence.observe("suspension", {"sin_motivo": 422, "coordinador": 403, "generar_suspendido": 409,
                                    "worker_respeta_suspension": True, "orden_anterior": kept["status"],
                                    "reanudar": 200, "cambiar_frecuencia": 422,
                                    "lista_nueva_solo_en_orden_nueva": True,
                                    "historial": [h["action"] for h in history]})


# --------------------------------------------------------------------------- T-CR02-05


@pytest.mark.evidence("T-CR02-05", code_refs=["poc/backend/application/authorization.py:plan_relations",
                                              "poc/backend/application/authorization.py:work_order_relations"],
                      related={"decisions": ["E2-ADR-006", "E4-ADR-010"]},
                      expected="Planes: supervisor define, coordinador genera en su alcance, el resto no")
def test_plan_permissions_by_role_and_scope(api, fresh_db, evidence):
    body = {"title": "Plan", "locationId": "CIE-L-101", "category": "HVAC", "frequencyMonths": 3,
            "startsOn": "2026-10-01", "checklist": ["x"]}
    matrix = {
        "tecnico_crea_plan": api.login("TECH-021").post("/preventive-plans", body).status_code,
        "coordinador_crea_plan": api.login("coord-03").post("/preventive-plans", body).status_code,
        "coord_norte_genera_plan_sur": generate(api.login("coord-03"), "PM-503").status_code,
        "coord_sur_genera_plan_sur": generate(api.login("coord-04"), "PM-503").status_code,
        "solicitante_lee_plan": api.login("usr-017").get(f"/preventive-plans/{PLAN}").status_code,
        "solicitante_lista_planes": len(api.login("usr-017").get("/preventive-plans").json()),
        "director_lista_planes": len(api.login("dir-01").get("/preventive-plans").json()),
        "coord_norte_lista_planes": sorted(p["planId"] for p in api.login("coord-03").get("/preventive-plans").json()),
        "rol_inactivo_genera": generate(api.login("coord-99")).status_code,
    }
    assert matrix == {"tecnico_crea_plan": 403, "coordinador_crea_plan": 403, "coord_norte_genera_plan_sur": 403,
                      "coord_sur_genera_plan_sur": 201, "solicitante_lee_plan": 403, "solicitante_lista_planes": 0,
                      "director_lista_planes": 3, "coord_norte_lista_planes": ["PM-501", "PM-502"],
                      "rol_inactivo_genera": 403}
    # Quien ejecutó la preventiva no puede confirmarla (separación de funciones de H-03, intacta).
    sup, coord, tech, wo = preventive_in_progress(api)
    order = tech.get(f"/work-orders/{wo}").json()
    tech.post(f"/work-orders/{wo}/inspections", {"answers": answers(order)}, if_match=order["etag"])
    tech.post(f"/work-orders/{wo}/completions", if_match=tech.wo_etag(wo))
    self_confirm = tech.post(f"/work-orders/{wo}/confirmations", {"outcome": "CONFIRMED"}, if_match=tech.wo_etag(wo))
    rep = api.login("rep-CIE-01")
    rep_confirm = rep.post(f"/work-orders/{wo}/confirmations", {"outcome": "CONFIRMED"}, if_match=rep.wo_etag(wo))
    assert (self_confirm.status_code, rep_confirm.status_code) == (403, 200)
    matrix |= {"tecnico_confirma_su_preventiva": 403, "representante_confirma_preventiva": 200}
    evidence.observe("matriz", matrix)


# --------------------------------------------------------------------------- T-CR02-06


@pytest.mark.evidence("T-CR02-06", code_refs=["poc/migrations/versions/0002_preventive_plans.py"],
                      related={"decisions": ["E4-ADR-010"]},
                      expected="0001 → 0002 conserva las órdenes de la Evaluación 3 tal como estaban (REACTIVE)")
def test_migration_keeps_evaluation_3_data(api, fresh_db, evidence):
    # Estado de la Evaluación 3: una orden reactiva completa (con asignación y auditoría) más la semilla.
    student, coord = api.login("usr-017"), api.login("coord-03")
    etag = insert_request(fresh_db, "SR-MIG", "usr-017", "ADM-201", category="ELECTRICAL")
    approved = coord.post("/requests/SR-MIG/triage", {"action": "APPROVE_CREATE_WO", "category": "ELECTRICAL",
                                                      "validatedUrgency": "HIGH", "assigneeId": "TECH-021"},
                          if_match=etag)
    assert approved.status_code == 201, approved.text
    with fresh_db.begin() as c:  # quitar los planes sembrados: la base de la E3 no los tenía
        c.execute(text("DELETE FROM preventive_plan"))  # sin CASCADE: ninguna orden los referencia todavía
    cols = ("work_order_id, request_id, triage_id, location_id, category, discriminator, urgency, status, due_at, "
            "policy_version, row_version, created_at")
    alembic = [sys.executable, "-m", "alembic", "-x", f"url={DATABASE_URL_TEST}"]
    subprocess.check_call([*alembic, "downgrade", "0001"], cwd=POC)
    e3_orders = rows(fresh_db, f"SELECT {cols} FROM work_order ORDER BY work_order_id")
    assert {o["work_order_id"] for o in e3_orders} >= {"WO-3000", approved.json()["workOrder"]["workOrderId"]}
    e3_counts = {t: scalar(fresh_db, f"SELECT count(*) FROM {t}") for t in
                 ("work_order", "assignment", "audit_event", "outbox_event", "triage_record")}
    assert scalar(fresh_db, "SELECT count(*) FROM information_schema.columns WHERE table_name = 'work_order' "
                            "AND column_name = 'origin'") == 0
    subprocess.check_call([*alembic, "upgrade", "head"], cwd=POC)
    e4_orders = rows(fresh_db, f"SELECT {cols} FROM work_order ORDER BY work_order_id")
    assert e4_orders == e3_orders
    assert {t: scalar(fresh_db, f"SELECT count(*) FROM {t}") for t in e3_counts} == e3_counts
    assert scalar(fresh_db, "SELECT count(*) FROM work_order WHERE origin <> 'REACTIVE'") == 0
    wo = approved.json()["workOrder"]["workOrderId"]
    view = coord.get(f"/work-orders/{wo}").json()  # la API nueva lee la orden de la E3 sin adaptación manual
    assert (view["origin"], view["lineage"], view["requestId"]) == ("REACTIVE", None, "SR-MIG")
    assert student.get("/requests/SR-MIG/status").status_code == 200
    evidence.observe("migracion", {"ordenes_e3": [o["work_order_id"] for o in e3_orders], "identicas": True,
                                   "conteos_antes_y_despues": e3_counts, "origen_asignado": "REACTIVE"})


# --------------------------------------------------------------------------- T-CR02-07


@pytest.mark.evidence("T-CR02-07", code_refs=["poc/backend/application/triage.py:TriageApplicationService.decide"],
                      related={"rules": ["CR-02 «los reportes reactivos continúan»"], "decisions": ["E2-ADR-003"]},
                      expected="Una preventiva activa no bloquea un reporte reactivo en la misma ubicación y categoría")
def test_reactive_reports_continue_next_to_preventive_orders(api, fresh_db, evidence):
    sup, coord = api.login("sup-01"), api.login("coord-03")
    pm = generate(sup)
    assert pm.status_code == 201
    etag = insert_request(fresh_db, "SR-R1", "usr-052", "CIE-L-101", category="HVAC")
    r = coord.post("/requests/SR-R1/triage", {"action": "APPROVE_CREATE_WO", "category": "HVAC",
                                              "validatedUrgency": "MEDIUM"}, if_match=etag)
    assert r.status_code == 201, r.text
    etag2 = insert_request(fresh_db, "SR-R2", "usr-017", "CIE-L-101", category="HVAC")
    dup = coord.post("/requests/SR-R2/triage", {"action": "APPROVE_CREATE_WO", "category": "HVAC",
                                                "validatedUrgency": "MEDIUM"}, if_match=etag2)
    assert dup.status_code == 409 and dup.json()["existingWorkOrderId"] == r.json()["workOrder"]["workOrderId"]
    in_room = coord.get("/work-orders", params={"locationId": "CIE-L-101"}).json()
    listed = {o["workOrderId"]: o["origin"] for o in in_room}
    assert listed[pm.json()["workOrder"]["workOrderId"]] == "PREVENTIVE"
    assert listed[r.json()["workOrder"]["workOrderId"]] == "REACTIVE"
    evidence.observe("convivencia", {"preventiva": pm.json()["workOrder"]["workOrderId"],
                                     "reactiva_misma_ranura": r.json()["workOrder"]["workOrderId"],
                                     "segundo_reporte_reactivo": "409 DUPLICATE_CANDIDATE_EXISTS (E2-ADR-003 intacto)"})
