"""Supervisor / coordinador / director: planes preventivos, períodos, resultados y correctivos (CR-02)."""

import streamlit as st

from web.ui import footer, label, refresh_button, show_result

api = st.session_state.get("api")
st.title("🗓️ Planes preventivos")
if api is None:
    st.stop()
st.caption("CR-02: un plan recurrente genera una orden por período; si la inspección falla, se crea una orden "
           "correctiva vinculada. Las reglas las aplica C-API; esta página solo las muestra.")
refresh_button("refresh_pm")
plans = api.get("/preventive-plans")
if not show_result(plans):
    footer(api)
    st.stop()

RESULT = {"PASSED": "✅ Aprobada", "FAILED": "❌ Falló", None: "— sin inspección"}
if plans.body:
    st.dataframe([{
        "Plan": p["planId"], "Título": p["title"], "Ubicación": p["locationName"], "Categoría": p["category"],
        "Cada (meses)": p["frequencyMonths"], "Estado": "⏸️ Suspendido" if p["status"] == "SUSPENDED" else "▶️ Activo",
        "Período vigente": (p["currentPeriod"] or {}).get("periodKey"),
        "¿Generado?": "Sí" if p["currentPeriodGenerated"] else "No", "Órdenes": p["ordersGenerated"],
        "Vencidas": p["overdueOrders"], "Último resultado": RESULT.get(p["lastResult"], p["lastResult"]),
    } for p in plans.body], hide_index=True, width="stretch")
else:
    st.info("No hay planes visibles en su alcance.")

if plans.body:
    pid = st.selectbox("Plan", [p["planId"] for p in plans.body],
                       format_func=lambda i: next(f"{p['planId']} · {p['title']}" for p in plans.body
                                                  if p["planId"] == i))
    detail = api.get(f"/preventive-plans/{pid}")
    if show_result(detail):
        plan = detail.body
        a, b, c, d = st.columns(4)
        a.metric("Estado", "Suspendido" if plan["status"] == "SUSPENDED" else "Activo")
        b.metric("Período vigente", (plan["currentPeriod"] or {}).get("periodKey", "—"))
        c.metric("Órdenes generadas", plan["ordersGenerated"])
        d.metric("Vencidas", plan["overdueOrders"])
        if plan["status"] == "SUSPENDED":
            st.warning(f"Suspendido el {plan['suspendedAt'][:16].replace('T', ' ')} UTC · motivo: "
                       f"{plan['suspendedReason']}")
        st.caption(f"{plan['locationName']} ({plan['campus']}) · {plan['category']} · desde {plan['startsOn']} · "
                   f"versión {plan['etag']} · sus relaciones: {', '.join(plan['yourRelations']) or '—'}")

        st.markdown("**Órdenes por período** (plan → orden → inspección → correctivo)")
        if plan["periods"]:
            st.dataframe([{
                "Período": x["periodKey"], "Orden": x["workOrderId"], "Estado": label(x["status"]),
                "Técnico": x["assigneeId"] or "—", "Vence (UTC)": x["dueAt"][:10], "Vencida": "⚠️" if x["overdue"]
                else "", "Inspección": x["inspectionId"] or "—", "Resultado": RESULT.get(x["result"], x["result"]),
                "Hallazgos": x["findings"] or "", "Correctiva": x["correctiveWorkOrderId"] or "—",
                "Estado correctiva": label(x["correctiveStatus"]) if x["correctiveStatus"] else "",
            } for x in plan["periods"]], hide_index=True, width="stretch")
        else:
            st.caption("Todavía no se ha generado ninguna orden para este plan.")

        g1, g2 = st.columns([2, 3])
        period = g1.text_input("Período (AAAA-MM; vacío = el vigente)", key=f"period-{pid}")
        if g1.button("Generar orden del período", key=f"gen-{pid}"):
            r = api.command(f"/preventive-plans/{pid}/generations", {"periodKey": period or None})
            if show_result(r):
                wo = r.body["workOrder"]["workOrderId"]
                if r.body["generated"]:
                    st.success(f"Se creó {wo} para el período {r.body['period']['periodKey']}.")
                else:
                    st.info(f"El período {r.body['period']['periodKey']} ya tenía su orden ({wo}). "
                            "No se generó otra.")
        with g2.expander("Lista de chequeo vigente"):
            for item in plan["checklist"]:
                st.markdown(f"- `{item['itemId']}` {item['text']}")

        if "SUPERVISOR" in plan["yourRelations"]:
            s1, s2 = st.columns(2)
            with s1.form(f"susp-{pid}"):
                if plan["status"] == "ACTIVE":
                    reason = st.text_input("Motivo de la suspensión (obligatorio)")
                    if st.form_submit_button("Suspender plan"):
                        show_result(api.command(f"/preventive-plans/{pid}/suspensions", {"reason": reason},
                                                etag=plan["etag"]), "Plan suspendido. Las órdenes anteriores se "
                                                                    "conservan.") and st.rerun()
                else:
                    st.caption("Reanudar no genera órdenes de los períodos saltados.")
                    if st.form_submit_button("Reanudar plan"):
                        show_result(api.command(f"/preventive-plans/{pid}/resumptions", etag=plan["etag"]),
                                    "Plan reanudado.") and st.rerun()
            with s2.form(f"rev-{pid}"):
                text = st.text_area("Lista de chequeo (un ítem por línea)",
                                    "\n".join(i["text"] for i in plan["checklist"]))
                if st.form_submit_button("Guardar lista (solo afecta órdenes nuevas)"):
                    items = [line.strip() for line in text.splitlines() if line.strip()]
                    show_result(api.command(f"/preventive-plans/{pid}/revisions", {"checklist": items},
                                            etag=plan["etag"]), "Lista actualizada.") and st.rerun()

        with st.expander("Historial del plan (auditoría)"):
            for h in plan["history"]:
                st.markdown(f"`#{h['seq']}` **{h['action']}** · {h['occurredAt'][:19]} · `{h['actorId']}`"
                            + (f" · motivo: {h['reason']}" if h["reason"] else ""))

if "SUPERVISOR" in api.roles:
    with st.expander("➕ Nuevo plan preventivo"):
        locs = api.get("/locations")
        with st.form("new-plan"):
            title = st.text_input("Título")
            loc = st.selectbox("Ubicación", [x["locationId"] for x in (locs.body or []) if x["active"]])
            cat = st.selectbox("Categoría", ["HVAC", "PLUMBING", "ELECTRICAL", "GENERAL"])
            freq = st.selectbox("Frecuencia (meses)", [1, 3, 6, 12], index=1)
            start = st.date_input("Inicio (se toma el primer día del mes)")
            items = st.text_area("Lista de chequeo (un ítem por línea)")
            if st.form_submit_button("Crear plan"):
                show_result(api.command("/preventive-plans", {
                    "title": title, "locationId": loc, "category": cat, "frequencyMonths": freq,
                    "startsOn": start.isoformat(), "checklist": [x.strip() for x in items.splitlines() if x.strip()],
                }), "Plan creado.") and st.rerun()
footer(api)
