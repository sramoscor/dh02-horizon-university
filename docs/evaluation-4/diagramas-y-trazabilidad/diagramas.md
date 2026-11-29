# Vistas de la arquitectura final (versión E4)

Describen el software entregado en `poc/`, con los mismos nombres que el código. Se actualizaron solo las vistas
que el cambio afecta; el resto de las vistas de la Evaluación 3
([`docs/evaluation-3/diagrams.md`](../../evaluation-3/diagrams.md)) sigue vigente.

Convención de colores: **azul = se mantiene**, **verde = se amplía**, **naranja = nuevo**.

## 1. Contexto y contenedores

Sin contenedores nuevos. Cambia lo que hace C-WORKER y lo que guarda C-DB.

```mermaid
flowchart LR
    U["Usuarios en navegador<br/>solicitante · coordinador · técnico ·<br/>supervisor · representante · director"]
    subgraph DH02["Frontera de DH-02 (Docker Compose)"]
        WEB["C-WEB · Streamlit :8501<br/>solo cliente HTTP<br/>+ página Planes preventivos"]
        API["C-API · FastAPI :8000<br/>reglas y autorización<br/>+ /preventive-plans, /inspections"]
        DB[("C-DB · PostgreSQL 17<br/>negocio, auditoría, outbox<br/>+ preventive_plan, inspection_record")]
        WK["C-WORKER<br/>entregas del outbox · refresco X-DIR<br/>+ genera el período vigente"]
    end
    XID["X-ID (simulado)"]
    XDIR["X-DIR (simulado)"]
    XN["X-NOTIFY (simulado)"]
    U --> WEB -->|"HTTP JSON /api/v1<br/>cookie + CSRF"| API
    API -->|"SQL transaccional"| DB
    WK -->|"SQL: lease del outbox,<br/>generación como actor de sistema"| DB
    API -->|"aserción de login"| XID
    WK --> XDIR
    WK --> XN
    classDef keep fill:#e8f1fb,stroke:#2f6fb2,color:#0b2540
    classDef grow fill:#e3f4ef,stroke:#159a86,color:#0b2540
    class U,XID,XDIR,XN keep
    class WEB,API,DB,WK grow
```

## 2. Componentes: antes y después

```mermaid
flowchart TB
    subgraph E3["ANTES · Evaluación 3"]
        direction TB
        H3["http/routes.py"] --> T3["Triaje<br/>TriageApplicationService"]
        H3 --> W3["Órdenes de Trabajo<br/>WorkOrderService"]
        T3 --> W3
        W3 --> P3["Políticas<br/>Assignment / Sla"]
        W3 --> A3["Auditoría + Outbox<br/>record_audit · emit_event"]
        W3 --> R3["Persistencia<br/>SqlUnitOfWork"]
    end
    subgraph E4["DESPUÉS · Evaluación 4"]
        direction TB
        H4["http/routes.py<br/>+ /preventive-plans, /inspections"] --> T4["Triaje<br/>TriageApplicationService"]
        H4 --> W4["Órdenes de Trabajo<br/>WorkOrderService<br/>+ origen, linaje, inspección para completar"]
        H4 --> PM["Mantenimiento preventivo<br/>PreventiveMaintenanceService"]
        WK4["bootstrap/worker.py<br/>job de generación"] --> PM
        T4 --> W4
        PM -->|"load_order_context,<br/>work_order_dto"| W4
        PM --> D4["domain/preventive.py<br/>períodos · lista · inspección<br/>PLAN_TRANSITIONS"]
        PM --> P4["Políticas<br/>Assignment / Sla"]
        W4 --> P4
        PM --> A4["Auditoría + Outbox"]
        W4 --> A4
        PM --> R4["Persistencia<br/>+ SqlPreventive"]
        W4 --> R4
    end
    classDef keep fill:#e8f1fb,stroke:#2f6fb2,color:#0b2540
    classDef grow fill:#e3f4ef,stroke:#159a86,color:#0b2540
    classDef new fill:#fdeee3,stroke:#c4622d,color:#0b2540
    class H3,T3,W3,P3,A3,R3,T4,P4,A4 keep
    class H4,W4,R4 grow
    class PM,D4,WK4 new
```

| Componente | Cambio | Función del cambio |
|---|---|---|
| `PreventiveMaintenanceService` | **Nuevo** | Coordina plan → período → orden → inspección → correctivo. No decide el ciclo de vida de la orden. |
| `domain/preventive.py` | **Nuevo** | Reglas puras: calendario de períodos, validación de la lista de chequeo, cálculo del resultado de la inspección. |
| `PLAN_TRANSITIONS` (`domain/transitions.py`) | **Nuevo** | Ciclo de vida del plan con actores y motivo obligatorio, evaluado por el mismo `plan_transition` de la E3. |
| `SqlPreventive` | **Nuevo** | Planes e inspecciones; traduce la segunda inspección a 409. |
| Job de generación del worker | **Nuevo** | Llama al servicio como actor de sistema cada `PREVENTIVE_GENERATION_SECONDS`. |
| `WorkOrderService` | **Se amplía** | Expone `load_order_context` para el módulo nuevo; exige inspección para completar una preventiva; agrega `origin` y `lineage` a las lecturas e incluye el plan y la inspección en el historial. |
| `AuthorizationService` | **Se amplía** | `plan_relations`, `can_read_plan` y la relación `PLAN_SUPERVISOR`. |
| `SqlWorkOrders` | **Se amplía** | Columnas nuevas, consultas por plan/período e inspección, traducción del índice único nuevo. |
| Triaje, Solicitudes, Políticas, Outbox, Identidad | **Se mantienen** | Sin cambios de código. |

### Interfaces nuevas del contrato `/api/v1`

| Método y ruta | Quién | Respuesta |
|---|---|---|
| `GET /preventive-plans` | supervisor, coordinador (su alcance), director | Planes con período vigente, órdenes generadas, vencidas y último resultado |
| `POST /preventive-plans` | supervisor con alcance | 201 + `ETag` del plan |
| `GET /preventive-plans/{id}` | ídem lectura | Plan, órdenes por período con inspección y correctivo, historial |
| `POST /preventive-plans/{id}/revisions` · `If-Match` | supervisor | Título o lista; 422 si intenta cambiar frecuencia, ubicación, categoría o inicio |
| `POST /preventive-plans/{id}/suspensions` · `If-Match` | supervisor | Exige `reason`; registra fecha |
| `POST /preventive-plans/{id}/resumptions` · `If-Match` | supervisor | — |
| `POST /preventive-plans/{id}/generations` | supervisor, coordinador con alcance | **201** creada · **200** ya existía (`generated: false`) · **409** plan suspendido |
| `POST /work-orders/{id}/inspections` · `If-Match` | técnico asignado, orden `IN_PROGRESS` | 201 con `result`, `defects` y `correctiveWorkOrder` (o `null`) · 409 si ya hay inspección |

## 3. Comportamiento del cambio

### Estados del plan

```mermaid
stateDiagram-v2
    [*] --> ACTIVE: crear (supervisor)
    ACTIVE --> ACTIVE: generar período (supervisor · coordinador · worker)<br/>modificar título o lista (supervisor)
    ACTIVE --> SUSPENDED: suspender (supervisor, motivo obligatorio, fecha)
    SUSPENDED --> SUSPENDED: generar → 409 (no genera)<br/>modificar (supervisor)
    SUSPENDED --> ACTIVE: reanudar (supervisor; no recupera períodos saltados)
    note right of SUSPENDED
        Las órdenes ya generadas no se
        borran ni se cancelan (CR-02-BR-05)
    end note
```

### Orden preventiva: el mismo ciclo de vida con una guarda nueva

```mermaid
stateDiagram-v2
    [*] --> CREATED: generar plan + período (una sola vez)
    CREATED --> ASSIGNED: asignar (AssignmentPolicy de la E3)
    ASSIGNED --> IN_PROGRESS: iniciar (técnico)
    IN_PROGRESS --> IN_PROGRESS: registrar inspección (técnico, una vez)
    IN_PROGRESS --> PENDING_CONFIRMATION: completar<br/>[guarda nueva: exige inspección]
    PENDING_CONFIRMATION --> CLOSED: confirmar (representante o PLAN_SUPERVISOR; no el ejecutor)
    PENDING_CONFIRMATION --> REOPENED: reabrir con motivo
```

### Secuencia V-SEQ-05: inspección fallida → correctivo vinculado

```mermaid
sequenceDiagram
    autonumber
    actor T as TECH-021 (técnico asignado)
    participant W as C-WEB (Mi trabajo)
    participant A as C-API · PreventiveMaintenanceService
    participant D as Dominio · evaluate_inspection
    participant DB as C-DB (una transacción)
    T->>W: responde la lista (CHK-4 = DEFECT + nota) y hallazgos
    W->>A: POST /work-orders/WO-3001/inspections · If-Match · Idempotency-Key · CSRF
    A->>DB: BEGIN · SELECT orden FOR UPDATE
    A->>A: relaciones del actor → ASSIGNED_TECHNICIAN · origen PREVENTIVE · estado IN_PROGRESS · versión
    alt otro técnico, orden reactiva, no iniciada o versión vieja
        A-->>W: 403 / 409 / 412 sin efectos
    end
    A->>D: lista completa, notas, hallazgos
    D-->>A: FAILED · defectos [CHK-4]
    A->>DB: INSERT inspection_record (inmutable; UNIQUE por orden)
    A->>DB: INSERT audit_event INSPECTION_RECORDED
    A->>DB: INSERT work_order CORRECTIVE · source_inspection_id · CREATED · due_at por SlaPolicy
    A->>DB: INSERT audit_event WORK_ORDER_CREATED · INSERT outbox CorrectiveWorkOrderCreated
    A->>DB: INSERT command_receipt · COMMIT
    alt falla antes del COMMIT
        DB-->>A: ROLLBACK: ni inspección ni correctivo (T-CR02-02)
    end
    A-->>W: 201 {result: FAILED, correctiveWorkOrder: WO-3002}
    Note over W,DB: El coordinador asigna WO-3002 con el flujo de siempre.<br/>Desde cualquiera de las dos órdenes se ve plan → preventiva → inspección → correctiva.
```

### Secuencia V-SEQ-06: generación concurrente del mismo período

```mermaid
sequenceDiagram
    participant S as Supervisor (API)
    participant K as C-WORKER (job)
    participant DB as C-DB
    par
        S->>DB: SELECT plan FOR SHARE · ¿existe plan+período? → no
    and
        K->>DB: SELECT plan FOR SHARE · ¿existe plan+período? → no
    end
    S->>DB: INSERT work_order (PM-501, 2026-10)
    K->>DB: INSERT work_order (PM-501, 2026-10) → espera el índice
    S->>DB: COMMIT → 201 WO-3001
    DB-->>K: violación de uq_work_order_plan_period
    K->>DB: SELECT la orden ganadora → 200 «ya existía WO-3001»
```

## 4. Datos y ejecución

```mermaid
erDiagram
    LOCATION_PROJECTION ||--o{ PREVENTIVE_PLAN : "se inspecciona en"
    PREVENTIVE_PLAN ||--o{ WORK_ORDER : "genera (1 por período)"
    WORK_ORDER ||--o| INSPECTION_RECORD : "preventiva tiene 0..1"
    INSPECTION_RECORD ||--o| WORK_ORDER : "origina 0..1 correctiva"
    MAINTENANCE_REQUEST ||--o| WORK_ORDER : "reactiva (sin cambios)"
    WORK_ORDER ||--o{ AUDIT_EVENT : "historial"
    PREVENTIVE_PLAN ||--o{ AUDIT_EVENT : "historial (suspensiones)"
    PREVENTIVE_PLAN {
        text plan_id PK "PM-501"
        text location_id FK
        text category
        int frequency_months "1 | 3 | 6 | 12"
        date starts_on "día 1"
        jsonb checklist
        text status "ACTIVE | SUSPENDED"
        text suspended_reason
        timestamptz suspended_at
        int row_version
    }
    WORK_ORDER {
        text work_order_id PK
        text origin "NUEVO: REACTIVE | PREVENTIVE | CORRECTIVE"
        text request_id "ahora opcional (no en REACTIVE)"
        text triage_id "ahora opcional (no en REACTIVE)"
        text plan_id FK "NUEVO"
        text period_key "NUEVO · UNIQUE(plan_id, period_key)"
        text source_inspection_id FK "NUEVO · UNIQUE"
        jsonb checklist "NUEVO: copia al generar"
    }
    INSPECTION_RECORD {
        text inspection_id PK "INS-7001"
        text work_order_id FK "UNIQUE"
        text plan_id FK
        text inspector_id
        text result "PASSED | FAILED"
        jsonb answers
        text findings "obligatorio si FAILED"
    }
```

**Restricciones que protegen las reglas en la base de datos** (`0002_preventive_plans.py`):

| Restricción | Regla |
|---|---|
| `ck_work_order_origin` | Una orden REACTIVE sigue exigiendo solicitud y triaje (E2-ADR-001); una PREVENTIVE exige plan, período y lista; una CORRECTIVE exige inspección. |
| `uq_work_order_plan_period` | CR-02-BR-02 |
| `uq_inspection_work_order` + `trg_inspection_record_immutable` | CR-02-BR-07 |
| `uq_work_order_source_inspection` | SUP-10: un correctivo por inspección |
| `ck_plan_suspension` | CR-02-BR-05: un plan suspendido tiene motivo y fecha |
| `ck_inspection_findings` | CR-02-BR-03: una inspección fallida tiene hallazgos |

**Ejecución.** Igual que en la E3: todo corre en Docker Compose en una sola máquina (R-011). Los servicios
simulados siguen siendo X-ID, X-DIR y X-NOTIFY; CR-02 no agrega dependencias externas (no hay sensores ni
registro de activos). La migración 0002 la aplica el servicio `migrate` antes de que arranquen `api` y `worker`.
