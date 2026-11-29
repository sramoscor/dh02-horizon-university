# Evaluación 4 — «El problema cambió. Demuestren la evolución.»

**Equipo:** María Fernanda Romero · Sebastián Brito · Samuel Ramos
**Proyecto:** DH-02 · Sistema de Gestión de Mantenimiento y Órdenes de Trabajo del Campus
**Solicitud de cambio:** CR-02 · planes preventivos con inspecciones
**Versión E4:** rama `eval-4`, commit de la evidencia indicado en [`poc/evidence/SUMMARY.md`](../../poc/evidence/SUMMARY.md)

## Alcance realmente implementado

Versión E3 → **cambio aplicado** → versión E4:

- **Antes (E3):** el trabajo solo nacía de un reporte: solicitud → triaje → orden → asignación → ejecución →
  confirmación, con auditoría, outbox, unicidad bajo concurrencia y autorización por relación.
- **Cambio (CR-02):** un plan recurrente sobre una ubicación y una categoría genera **una** orden preventiva por
  período (también si lo intentan a la vez el supervisor, el coordinador y el worker). El técnico registra la
  inspección con su lista de chequeo; si hay defectos, se crea **en la misma transacción** una orden correctiva
  vinculada a esa inspección. Suspender o modificar un plan no borra nada; la suspensión guarda motivo y fecha.
- **Después (E4):** las preventivas y correctivas usan el mismo ciclo de vida de la orden de la E3. El flujo
  reactivo no cambió y se volvió a probar completo.

No se implementó: registro de activos, sensores, compras (fuera de alcance de la CR), alertas activas de
preventivas vencidas, ni los pendientes de la E3 (jobs de atraso y cierre automático, proxy con TLS). Ver
[`estado-y-limites.md`](estado-y-limites.md).

## Índice de evidencia (rutas relativas)

| Qué | Dónde |
|---|---|
| Cambio, reglas CR-02-BR-01…07, supuestos, preguntas al cliente, **análisis de impacto** por zona, riesgos, pendientes de la E3 | [`cambio-e-impacto/cambio-e-impacto.md`](cambio-e-impacto/cambio-e-impacto.md) |
| Decisiones: **E4-ADR-010/011/012** y estado (mantenida, refinada) de E2-ADR-001…009 | [`arquitectura-y-adrs/adrs.md`](arquitectura-y-adrs/adrs.md) |
| Vistas de la versión entregada: contenedores, componentes antes/después, estados, secuencias, datos | [`diagramas-y-trazabilidad/diagramas.md`](diagramas-y-trazabilidad/diagramas.md) |
| Cadena regla → decisión → componente → archivo:función → prueba | [`diagramas-y-trazabilidad/trazabilidad.md`](diagramas-y-trazabilidad/trazabilidad.md) |
| Estado de cada capacidad (implementado / simulado / diseñado / pendiente), hallazgos H-10…14, límites | [`estado-y-limites.md`](estado-y-limites.md) |
| Guion del video (5:30) | [`guion-video.md`](guion-video.md) |
| Instalar, ejecutar, adaptar datos, usuarios de prueba, recorrido del cambio | [`../../poc/README.md`](../../poc/README.md) |
| Código del cambio | [`../../poc/backend/application/preventive.py`](../../poc/backend/application/preventive.py), [`../../poc/backend/domain/preventive.py`](../../poc/backend/domain/preventive.py), [`../../poc/migrations/versions/0002_preventive_plans.py`](../../poc/migrations/versions/0002_preventive_plans.py) |
| Pruebas del cambio | [`../../poc/tests/integration/test_preventive.py`](../../poc/tests/integration/test_preventive.py), [`../../poc/tests/unit/test_preventive_rules.py`](../../poc/tests/unit/test_preventive_rules.py) |
| **Resultados ejecutados** (cambio + regresión), con commit, entorno, comando y salida cruda | [`../../poc/evidence/SUMMARY.md`](../../poc/evidence/SUMMARY.md) · `poc/evidence/T-*.yaml` · `poc/evidence/raw/` |
| Datos sintéticos | [`../../poc/fixtures/`](../../poc/fixtures/) (usuarios, directorio, semilla con los planes PM-501…503) |

## Resultado de la verificación

Corrida oficial con `bash scripts/t_env_01.sh` (equivale a `make env-check`): borra contenedores y volúmenes,
arranca desde cero, siembra, prueba de humo y suite completa.

| Dato | Valor |
|---|---|
| Commit del código evaluado | `29291d6` (rama `eval-4`; árbol sin cambios sin confirmar). Los commits posteriores solo agregan evidencia y documentación. |
| Fecha y responsable | 2026-11-29 05:00–05:04 UTC · Sebastián Brito |
| Entorno | Docker Desktop sobre WSL2 · contenedor `test` con Python 3.13.17 · PostgreSQL 17.10 · simuladores en `mocks` |
| Arranque desde cero (T-ENV-01) | **PASSED** · [`t-env-01-20261129T050024Z.log`](../../poc/evidence/raw/t-env-01-20261129T050024Z.log) |
| pytest | **169 pasaron, 0 fallaron** (incluye las lentas: carreras de 100 ensayos y caída de 2 min) · [`pytest-20261129T050107Z.log`](../../poc/evidence/raw/pytest-20261129T050107Z.log) |
| Catálogo | **25 PASSED · 0 FAILED · 11 NOT_EXECUTED** — las 7 del cambio (T-CR02-01…07) y las 18 de la E3 pasan; las 11 sin ejecutar son las mismas pendientes de la E3 |
| Job del worker en contenedores | Primer ciclo a los 300 s generó WO-3001/3002/3003 (una por plan activo) · [`worker-preventive-20261129T0505Z.log`](../../poc/evidence/raw/worker-preventive-20261129T0505Z.log) |
| Paquete descomprimido en carpeta limpia | El ZIP (`git archive` de la rama `eval-4`), sin `.git` ni `.env`: `docker compose up` sano, humo **OK** y **166 pruebas pasaron** (`-m "not slow"`) · [`zip-clean-check-20261129.log`](../../poc/evidence/raw/zip-clean-check-20261129.log) |
| Interfaz | Revisada a mano en el navegador: generar dos veces (201 y luego «ya tenía su orden»), inspección con defecto → «FAILED · se creó la orden correctiva». Sin prueba automática. |
