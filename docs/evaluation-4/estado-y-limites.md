# Estado de cada capacidad, hallazgos y límites — versión E4

Vocabulario del enunciado: **Implementado** = existe en esta versión · **Simulado** = servicio externo simulado ·
**Diseñado** = definido, no construido · **Pendiente** = falta resolverlo o terminarlo. «Verificado» exige un
registro con estado PASSED en [`poc/evidence/`](../../poc/evidence/SUMMARY.md).

## CR-02

| Capacidad | Estado | Verificación |
|---|---|---|
| Definir plan preventivo (ubicación, categoría, frecuencia, lista de chequeo) | **Implementado** | T-CR02-01, T-CR02-05 |
| Generar la orden de un período (supervisor o coordinador) sin duplicar | **Implementado** | T-CR02-01 |
| Generación automática del período vigente por el worker | **Implementado** (cada 300 s, configurable) | T-CR02-01 (el job llamado en proceso); en contenedores: log del primer ciclo en `poc/evidence/raw/worker-preventive-20261129T0505Z.log` (sin registro YAML) |
| Asignar la preventiva a personal calificado | **Implementado** (reutiliza `AssignmentPolicy` de la E3) | T-CR02-02 |
| Inspección con lista de chequeo y hallazgos; resultado calculado | **Implementado** | T-CR02-02, T-CR02-03 |
| No completar una preventiva sin inspección | **Implementado** | T-CR02-03 |
| Orden correctiva vinculada, en la misma transacción | **Implementado** | T-CR02-02 |
| Inspección inmutable | **Implementado** (servicio + trigger en la base) | T-CR02-03 |
| Suspender con motivo y fecha; reanudar; modificar la lista sin tocar el pasado | **Implementado** | T-CR02-04 |
| Vista del supervisor: vencimientos, resultados, correctivos, historial | **Implementado** (página Planes preventivos y `GET /preventive-plans/{id}`) | T-CR02-02/04 (API); la página se revisó a mano en el navegador, sin prueba automática |
| Confirmación de preventivas y correctivas sin solicitante | **Implementado** (representante o supervisor; el ejecutor no) | T-CR02-02, T-CR02-05 |
| Adaptación de los datos de la E3 | **Implementado** (sin migración de filas) | T-CR02-06 |
| Alertas de vencimiento de preventivas al supervisor | **Diseñado, no implementado**: el vencimiento se ve en la página y en `overdueOrders`, pero no hay aviso activo (depende del job de atrasos pendiente de la E3) | — |
| Registro de activos, sensores, compras | **Fuera de alcance** (lo dice la CR) | — |
| Datos de ubicación e identidad | **Simulado** (X-DIR, X-ID, sin cambios) | T-CONTRACT-01 |
| Notificaciones de los eventos nuevos | **Simulado** (X-NOTIFY, mismo outbox) | T-INT-01/02 cubren el mecanismo; los eventos nuevos se verifican en el outbox (T-CR02-02), no su entrega |

El estado del resto del sistema (lo que venía de la Evaluación 3) está en
[`docs/evaluation-3/status-matrix.md`](../evaluation-3/status-matrix.md) y no cambió, salvo lo indicado en la
sección 6 de [`cambio-e-impacto.md`](cambio-e-impacto/cambio-e-impacto.md).

## Hallazgos de la Evaluación 4

| ID | Hallazgo | Decisión |
|---|---|---|
| H-10 | `make test` (pytest como script) no encontraba el paquete `backend`: `tests/` no es un paquete y pytest solo agregaba `tests/` a la ruta. La evidencia de la E3 no lo detectó porque usa `python -m` (que agrega el directorio actual). | `pythonpath = ["."]` en `poc/pyproject.toml`. |
| H-11 | En un clon hecho en Windows (Git con `core.autocrlf=true`) los scripts quedaban con fin de línea CRLF y fallaban en Linux. | `.gitattributes` fija LF para `*.sh`, `Makefile`, `*.py`, `*.yml` y `*.sql`. |
| H-12 | La primera versión de T-CR02-06 vaciaba `preventive_plan` con `TRUNCATE … CASCADE`, que borra **en cascada todas las órdenes** (por la nueva FK `work_order.plan_id`) y hacía pasar la comparación con dos listas vacías. Se detectó porque la API devolvía 404 para una orden recién creada. | La prueba usa `DELETE` y además comprueba que las órdenes de la E3 estén en la lista. Lección para `demo-reset`: el `TRUNCATE` ya incluía todas las tablas, así que no hay pérdida inesperada allí. |
| H-13 | El script `t_env_01.sh` dependía de GNU Make, que no siempre existe en Windows. | El script ejecuta directamente los comandos de Compose que usa el Makefile; `make env-check` sigue funcionando igual. |
| H-14 | `tests/unit/test_preventive.py` e `tests/integration/test_preventive.py` chocaban en la colección de pytest (mismo nombre de módulo, sin paquetes). | La unitaria se llama `test_preventive_rules.py`. |

## Límites y defectos conocidos

- **Supuestos sin confirmar.** SUP-01…12 ([`cambio-e-impacto.md` §3](cambio-e-impacto/cambio-e-impacto.md#3-supuestos-del-equipo-no-confirmados-por-el-cliente)).
  En particular, quién confirma una preventiva y si el correctivo debe esperar revisión.
- **Sin la ficha CR-02 en Markdown.** Las reglas se tomaron de las diapositivas.
- **Reanudar no recupera períodos saltados** y suspender no cancela lo ya generado (SUP-09), por diseño.
- **Generación del worker:** las pruebas llaman al job en proceso; en contenedores la evidencia es el log del
  primer ciclo, no un registro YAML. No se observó en contenedores un segundo ciclo (que debería reportar
  `existing=3`).
- **Después de migrar hay que reiniciar** `api` y `worker` (lo hace `make up`: el servicio `migrate` corre
  antes). Un proceso que siga con conexiones abiertas de antes de la migración no conoce las columnas nuevas.
- **La interfaz** (páginas Planes preventivos y la inspección en Mi trabajo) se revisó a mano en el navegador
  contra los contenedores; no tiene pruebas automáticas (igual que en la E3, H-09).
- Siguen abiertos los límites de la E3: un solo despliegue (R-011), auditoría frente a un superusuario de la
  base (R-014), cookie sin `Secure` y sin TLS (D-10), y los pendientes P1 listados en `cambio-e-impacto.md` §6.
- **Códigos de commit de la Evaluación 3.** El historial del repositorio se reescribió el 2026-11-28 (solo
  mensajes de commit; los archivos no cambiaron). Por eso los registros de la E3 citan commits que ya no existen
  (por ejemplo `466210e`, hoy `2b3da2c` en la rama `eval-3-increment`). La evidencia vigente es la de la E4,
  generada sobre el commit `29291d6`.
