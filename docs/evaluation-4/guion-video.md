# Guion del video — Evaluación 4 (5:30)

**Antes de grabar**
1. `cd poc` y `make up` (o `bash scripts/t_env_01.sh` en Windows sin Make; ver `poc/README.md`).
2. Panel de demostración → **Reiniciar demo** (o `make demo-reset`). Estado inicial: planes PM-501, PM-502 y
   PM-503 activos, **sin órdenes preventivas**.
3. Para que el worker no genere el período mientras grabas, en `poc/.env` pon `PREVENTIVE_GENERATION_SECONDS=0`
   y vuelve a correr `make up`. Al final de la escena 3 se puede volver a 300 para mostrarlo.
4. Abre en otra pestaña: [`docs/evaluation-4/arquitectura-y-adrs/adrs.md`](arquitectura-y-adrs/adrs.md),
   [`diagramas.md`](diagramas-y-trazabilidad/diagramas.md) y [`poc/evidence/SUMMARY.md`](../../poc/evidence/SUMMARY.md).

Todo es la misma versión del ZIP (commit indicado en `SUMMARY.md`).

| Tiempo | Escena | Qué se muestra | Qué se dice (idea, no leer) |
|---|---|---|---|
| **0:00–0:40** | 1 · Problema y cambio | Diapositiva o `cambio-e-impacto.md` §1–2 | «En la E3 el trabajo solo nacía de un reporte. La Oficina ahora exige inspeccionar antes de que algo falle: CR-02. Mostramos tres cosas: un plan genera una orden por período sin duplicar; una inspección fallida crea un correctivo vinculado; y el flujo reactivo de la E3 sigue igual.» |
| **0:40–1:50** | 2 · Arquitectura y decisiones | `diagramas.md` §2 (antes/después) y `adrs.md` | «No rehicimos nada: agregamos un módulo, Mantenimiento preventivo, que crea órdenes y reutiliza asignación, SLA, auditoría y outbox (E4-ADR-010). Descartamos ampliar Órdenes de Trabajo y descartamos crear solicitudes falsas. La garantía de "no duplicar" la da un índice único en la base, igual que en la E3 con las órdenes activas (E4-ADR-011). Y el correctivo nace en la misma transacción que la inspección (E4-ADR-012).» Señalar `ck_work_order_origin`: una orden reactiva sigue exigiendo triaje. |
| **1:50–2:40** | 3 · Caso nuevo: generar sin duplicar | C-WEB como `sup-01` → **Planes preventivos** → PM-501 → **Generar orden del período** → «Se creó WO-3001». Pulsar otra vez → «ya tenía su orden (WO-3001). No se generó otra». Abrir el pie «Llamadas a C-API»: `201` y luego `200`. | «La segunda vez la API responde 200 con la misma orden. Esto no es la interfaz escondiendo el botón: es la base de datos. La prueba T-CR02-01 corre 15 carreras con supervisor, coordinador y worker a la vez y siempre queda una sola orden.» |
| **2:40–3:40** | 4 · Inspección fallida → correctivo | `coord-03` → **Orden** → WO-3001 → **Asignar** (la política elige a TECH-021 por especialidad). `TECH-021` → **Mi trabajo** → **Iniciar** → **Marcar finalizada** → error «Registre la inspección». Responder la lista con **Drenaje = Defecto** + nota + hallazgos → «FAILED · se creó la orden correctiva WO-3002». | «Primero el rechazo: sin inspección no se puede completar. Ahora el defecto: el sistema calcula FAILED y crea WO-3002 en la misma transacción.» `coord-03` → **Orden** → WO-3002: mostrar el recuadro «plan PM-501 → preventiva WO-3001 → inspección INS-7001 (FAILED) → correctiva WO-3002». |
| **3:40–4:00** | 5 · Regla de suspensión | `sup-01` → PM-502 → **Suspender plan** sin motivo (error) y con motivo → **Generar** → 409 «plan suspendido». | «Suspender exige motivo y fecha y no borra nada; un plan suspendido no genera.» |
| **4:00–4:20** | 6 · Flujo anterior (continuidad) | `usr-017` crea y envía una solicitud en CIE-L-101 (HVAC) → `coord-03` la toma y la aprueba → se crea una orden **reactiva** al lado de la preventiva. | «El reporte reactivo de la E3 sigue funcionando en la misma sala y categoría que la preventiva.» |
| **4:20–5:30** | 7 · Evidencia y límites | `poc/evidence/SUMMARY.md`: totales, filas T-CR02-01…07 y T-FUN-01; abrir `T-CR02-02.yaml` (commit, comando, observado). Luego `estado-y-limites.md`. | «Cada resultado dice commit, entorno, comando y lo observado. La migración 0002 no reescribió datos de la E3 (T-CR02-06). Límites: los supuestos SUP-01 a 12 no están confirmados por el cliente; no hay registro de activos ni sensores; siguen pendientes los jobs de atraso y cierre automático y el proxy con TLS.» |

**Frases que conectan diseño y software (para no quedarse en navegar pantallas):**
- Diseño: «Guardamos una copia de la lista en cada orden porque modificar el plan no puede cambiar el pasado» →
  mostrar `work_order.checklist` en el diagrama de datos.
- Implementación: «El correctivo lo crea `_create_corrective` dentro de `record_inspection`» → abrir
  `poc/backend/application/preventive.py`.
- Comprobación: «Si falla después de crear el correctivo, no queda nada» → `T-CR02-02.yaml`, `filas_cambiadas: 0`.
