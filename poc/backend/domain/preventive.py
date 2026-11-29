"""Mantenimiento preventivo (CR-02, Evaluación 4): planes, períodos e inspecciones.

Reglas puras del cambio, sin HTTP ni SQL (E2-ADR-002, T-ARCH-01). La persistencia y la coordinación viven en
`application/preventive.py`; la garantía de "un período, una orden" la da la base de datos (E4-ADR-011).

IDs de las reglas (docs/evaluation-4/cambio-e-impacto.md):
- CR-02-BR-01  Un plan recurrente se define sobre una ubicación y una categoría, con lista de chequeo.
- CR-02-BR-02  Plan + período generan como máximo una orden preventiva (regenerar no duplica).
- CR-02-BR-03  Una orden preventiva no se completa sin la lista de chequeo respondida y, si falla, sus hallazgos.
- CR-02-BR-04  Una inspección con algún defecto genera una orden correctiva vinculada a esa inspección.
- CR-02-BR-05  Suspender o modificar un plan no borra órdenes anteriores; la suspensión registra motivo y fecha.
- CR-02-BR-06  Un plan suspendido no genera órdenes nuevas.
- CR-02-BR-07  La inspección registrada no se reemplaza ni se edita.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from backend.domain.enums import (
    PLAN_FREQUENCIES,
    Category,
    ChecklistAnswer,
    InspectionResult,
    PlanStatus,
    Urgency,
)
from backend.domain.errors import InvalidStateTransition, ValidationFailed
from backend.domain.model import check_version

MAX_CHECKLIST_ITEMS = 30


# --------------------------------------------------------------------------- plan


@dataclass
class PreventivePlan:
    plan_id: str
    title: str
    location_id: str
    category: Category
    frequency_months: int
    starts_on: date
    checklist: list[dict[str, str]]
    status: str
    row_version: int
    created_by: str
    created_at: datetime
    suspended_reason: str | None = None
    suspended_at: datetime | None = None

    def etag(self) -> str:
        return f'"preventive-plan-{self.plan_id}-v{self.row_version}"'

    def snapshot(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "rowVersion": self.row_version,
            "title": self.title,
            "checklist": [i["itemId"] for i in self.checklist],
            "suspendedReason": self.suspended_reason,
        }

    def bump(self, expected_version: int | None) -> dict[str, Any]:
        check_version(self.row_version, expected_version)
        before = self.snapshot()
        self.row_version += 1
        return before

    def ensure_can_generate(self) -> None:
        """CR-02-BR-06: un plan suspendido no genera órdenes nuevas."""
        if self.status != PlanStatus.ACTIVE:
            raise InvalidStateTransition(
                "El plan está suspendido: no genera órdenes nuevas.", currentState=self.status,
                suspendedReason=self.suspended_reason,
            )


def parse_checklist(raw: Any) -> list[dict[str, str]]:
    """Normaliza la lista de chequeo: 1–30 ítems con texto; los IDs `CHK-n` los asigna el sistema."""
    if not isinstance(raw, list) or not raw:
        raise ValidationFailed("La lista de chequeo necesita al menos un ítem.", fields={"checklist": "obligatoria"})
    if len(raw) > MAX_CHECKLIST_ITEMS:
        raise ValidationFailed(f"Máximo {MAX_CHECKLIST_ITEMS} ítems.", fields={"checklist": "demasiados ítems"})
    items = []
    for i, entry in enumerate(raw, start=1):
        text = (entry.get("text") if isinstance(entry, dict) else entry) or ""
        text = str(text).strip()
        if not text or len(text) > 200:
            raise ValidationFailed("Cada ítem necesita un texto de 1 a 200 caracteres.",
                                   fields={f"checklist[{i - 1}]": "inválido"})
        items.append({"itemId": f"CHK-{i}", "text": text})
    return items


def parse_title(raw: Any) -> str:
    title = str(raw or "").strip()
    if not title or len(title) > 200:
        raise ValidationFailed("El título es obligatorio (máx. 200).", fields={"title": "inválido"})
    return title


def parse_frequency(raw: Any) -> int:
    try:
        months = int(raw)
    except (TypeError, ValueError):
        months = 0
    if months not in PLAN_FREQUENCIES:
        raise ValidationFailed("Frecuencia en meses: 1, 3, 6 o 12.", fields={"frequencyMonths": "inválida"})
    return months


def parse_start(raw: Any) -> date:
    """El calendario del plan arranca el primer día de un mes (SUP-04)."""
    try:
        value = date.fromisoformat(str(raw))
    except ValueError as exc:
        raise ValidationFailed("Fecha de inicio ISO (AAAA-MM-DD).", fields={"startsOn": "inválida"}) from exc
    return value.replace(day=1)


# --------------------------------------------------------------------------- períodos


@dataclass(frozen=True)
class Period:
    key: str  # "AAAA-MM" del primer mes del período
    starts_on: date
    ends_on: date  # exclusivo: primer día del período siguiente

    def due_at(self) -> datetime:
        """SUP-05: la orden preventiva vence al terminar su período (UTC, E2-AS-09)."""
        return datetime(self.ends_on.year, self.ends_on.month, self.ends_on.day, tzinfo=UTC)

    def to_dict(self) -> dict[str, str]:
        return {"periodKey": self.key, "startsOn": self.starts_on.isoformat(), "endsOn": self.ends_on.isoformat()}


def _add_months(d: date, months: int) -> date:
    total = d.year * 12 + (d.month - 1) + months
    return date(total // 12, total % 12 + 1, 1)


def _index(starts_on: date, frequency: int, day: date) -> int:
    return ((day.year - starts_on.year) * 12 + (day.month - starts_on.month)) // frequency


def period_at(starts_on: date, frequency: int, index: int) -> Period:
    start = _add_months(starts_on, index * frequency)
    return Period(f"{start.year:04d}-{start.month:02d}", start, _add_months(start, frequency))


def period_containing(starts_on: date, frequency: int, day: date) -> Period:
    if day < starts_on:
        raise ValidationFailed("El plan todavía no ha empezado.", fields={"periodKey": "antes del inicio"},
                               startsOn=starts_on.isoformat())
    return period_at(starts_on, frequency, _index(starts_on, frequency, day))


def resolve_period(plan: PreventivePlan, period_key: str | None, today: date) -> Period:
    """Período pedido o el vigente. Se admite el vigente, los anteriores y el siguiente (SUP-06)."""
    current = period_containing(plan.starts_on, plan.frequency_months, today)
    if not period_key:
        return current
    try:
        year, month = (int(p) for p in period_key.split("-"))
        first = date(year, month, 1)
    except ValueError as exc:
        raise ValidationFailed("periodKey con formato AAAA-MM.", fields={"periodKey": "inválido"}) from exc
    period = period_containing(plan.starts_on, plan.frequency_months, first)
    if period.starts_on != first:
        raise ValidationFailed("El período no coincide con el calendario del plan.",
                               fields={"periodKey": "no alineado"}, expected=period.key)
    if _index(plan.starts_on, plan.frequency_months, first) > _index(plan.starts_on, plan.frequency_months,
                                                                      today) + 1:
        raise ValidationFailed("Solo se genera el período vigente, uno anterior o el siguiente.",
                               fields={"periodKey": "demasiado lejano"})
    return period


def preventive_discriminator(plan_id: str, period_key: str) -> str:
    """Declara que la orden preventiva es un trabajo distinto en la ranura (E2-ADR-003 punto 2)."""
    return f"PM:{plan_id}:{period_key}"


def corrective_discriminator(inspection_id: str) -> str:
    return f"CORR:{inspection_id}"


# --------------------------------------------------------------------------- inspección


@dataclass(frozen=True)
class InspectionOutcome:
    result: InspectionResult
    answers: list[dict[str, str | None]]
    defects: list[str]
    findings: str | None


def evaluate_inspection(checklist: list[dict[str, str]], raw_answers: Any, findings: Any) -> InspectionOutcome:
    """CR-02-BR-03/04: todos los ítems respondidos una vez; un defecto exige nota; si falla, hallazgos.

    El resultado lo calcula el sistema (no lo declara el técnico): FAILED si hay al menos un DEFECT.
    """
    if not isinstance(raw_answers, list):
        raise ValidationFailed("Responda la lista de chequeo.", fields={"answers": "obligatorio"})
    known = {i["itemId"]: i["text"] for i in checklist}
    seen: dict[str, dict[str, str | None]] = {}
    for a in raw_answers:
        item_id = a.get("itemId") if isinstance(a, dict) else None
        if item_id not in known:
            raise ValidationFailed("Ítem desconocido en la lista de chequeo.", fields={"answers": f"{item_id}"})
        if item_id in seen:
            raise ValidationFailed("Ítem respondido dos veces.", fields={"answers": f"{item_id} duplicado"})
        try:
            answer = ChecklistAnswer(a.get("answer"))
        except ValueError as exc:
            raise ValidationFailed("Respuesta: OK, DEFECT o NOT_APPLICABLE.",
                                   fields={"answers": f"{item_id} inválida"}) from exc
        note = (a.get("note") or "").strip()[:500] or None
        if answer == ChecklistAnswer.DEFECT and not note:
            raise ValidationFailed("Un defecto necesita una nota que lo describa.",
                                   fields={"answers": f"{item_id} sin nota"})
        seen[item_id] = {"itemId": item_id, "text": known[item_id], "answer": answer.value, "note": note}
    missing = [i for i in known if i not in seen]
    if missing:
        raise ValidationFailed("Faltan ítems de la lista de chequeo.", fields={"answers": "incompleta"},
                               missing=missing)
    if all(v["answer"] == ChecklistAnswer.NOT_APPLICABLE for v in seen.values()):
        raise ValidationFailed("Ningún ítem aplicable: no hay inspección que registrar.",
                               fields={"answers": "sin ítems aplicables"})
    defects = [i for i, v in seen.items() if v["answer"] == ChecklistAnswer.DEFECT]
    text = (str(findings or "")).strip()[:2000] or None
    if defects and not text:
        raise ValidationFailed("Una inspección con defectos exige hallazgos.", fields={"findings": "obligatorio"})
    result = InspectionResult.FAILED if defects else InspectionResult.PASSED
    return InspectionOutcome(result, [seen[i] for i in known], defects, text)


def parse_corrective_urgency(raw: Any) -> Urgency:
    """SUP-07: el técnico propone la urgencia del correctivo; por defecto MEDIUM."""
    if raw in (None, ""):
        return Urgency.MEDIUM
    try:
        return Urgency(raw)
    except ValueError as exc:
        raise ValidationFailed("Urgencia del correctivo inválida.", fields={"correctiveUrgency": "inválida"}) from exc


# Urgencia de las órdenes preventivas (SUP-05): baja; su plazo es el fin del período, no el SLA por urgencia.
PREVENTIVE_URGENCY = Urgency.LOW
