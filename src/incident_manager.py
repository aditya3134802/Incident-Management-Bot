"""
Incident Management Core
Handles incident lifecycle, severity classification,
and automated response coordination.
"""
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional


class Severity(Enum):
    SEV1 = 1   # Customer-facing outage — all hands
    SEV2 = 2   # Partial outage / significant degradation
    SEV3 = 3   # Minor issue, limited customer impact
    SEV4 = 4   # Informational / proactive


class IncidentStatus(Enum):
    TRIGGERED = "triggered"
    ACKNOWLEDGED = "acknowledged"
    INVESTIGATING = "investigating"
    RESOLVED = "resolved"


@dataclass
class TimelineEvent:
    timestamp: datetime
    actor: str
    action: str
    details: str = ""

    def __str__(self) -> str:
        base = f"{self.timestamp.strftime('%H:%M:%S')} [{self.actor}] {self.action}"
        return f"{base}: {self.details}" if self.details else base


@dataclass
class Incident:
    id: str
    title: str
    severity: Severity
    status: IncidentStatus
    created_at: datetime
    commander: Optional[str] = None
    slack_channel: Optional[str] = None
    jira_ticket: Optional[str] = None
    resolved_at: Optional[datetime] = None
    timeline: list[TimelineEvent] = field(default_factory=list)
    affected_services: list[str] = field(default_factory=list)

    @property
    def duration_minutes(self) -> Optional[float]:
        if self.resolved_at:
            return (self.resolved_at - self.created_at).total_seconds() / 60
        return None

    @property
    def time_to_acknowledge_minutes(self) -> Optional[float]:
        ack_events = [e for e in self.timeline if e.action == "acknowledged"]
        if ack_events:
            return (ack_events[0].timestamp - self.created_at).total_seconds() / 60
        return None

    def add_event(self, actor: str, action: str, details: str = "") -> None:
        self.timeline.append(TimelineEvent(
            timestamp=datetime.utcnow(),
            actor=actor,
            action=action,
            details=details,
        ))

    def is_active(self) -> bool:
        return self.status != IncidentStatus.RESOLVED


class IncidentClassifier:
    """
    Classify incident severity from alert metadata using keyword matching.
    Production version extends this with ML classifier trained on historical incidents.
    """

    SEV1_KEYWORDS = frozenset({"outage", "down", "unavailable", "0%", "p0", "total failure"})
    SEV2_KEYWORDS = frozenset({"degraded", "latency", "error rate", "partial", "p1", "elevated"})
    SEV3_KEYWORDS = frozenset({"warning", "anomaly", "p2", "flapping", "slow"})

    def classify(self, alert_name: str, alert_labels: dict) -> Severity:
        """Classify severity from alert name and label set."""
        combined_text = (alert_name + " " + " ".join(str(v) for v in alert_labels.values())).lower()

        if any(kw in combined_text for kw in self.SEV1_KEYWORDS):
            return Severity.SEV1
        if any(kw in combined_text for kw in self.SEV2_KEYWORDS):
            return Severity.SEV2
        if any(kw in combined_text for kw in self.SEV3_KEYWORDS):
            return Severity.SEV3
        return Severity.SEV4


class IncidentManager:
    """
    Core incident lifecycle management.

    Integrations (Slack, PagerDuty, Jira) are injected as dependencies
    to keep this class testable and framework-agnostic.
    """

    def __init__(self, classifier: Optional[IncidentClassifier] = None):
        self.classifier = classifier or IncidentClassifier()
        self._incidents: dict[str, Incident] = {}

    def create_incident(
        self,
        title: str,
        severity: Optional[Severity] = None,
        alert_labels: Optional[dict] = None,
        reporter: str = "system",
        affected_services: Optional[list[str]] = None,
    ) -> Incident:
        """Open a new incident. Auto-classifies severity if not provided."""
        sev = severity or self.classifier.classify(title, alert_labels or {})

        incident = Incident(
            id=f"INC-{uuid.uuid4().hex[:8].upper()}",
            title=title,
            severity=sev,
            status=IncidentStatus.TRIGGERED,
            created_at=datetime.utcnow(),
            affected_services=affected_services or [],
        )
        incident.add_event(reporter, "opened", f"Severity: {sev.name}")
        self._incidents[incident.id] = incident
        return incident

    def acknowledge(self, incident_id: str, engineer: str) -> Incident:
        """Acknowledge an incident and assign a commander."""
        inc = self._get(incident_id)
        inc.status = IncidentStatus.ACKNOWLEDGED
        inc.commander = engineer
        inc.add_event(engineer, "acknowledged", f"Commander: {engineer}")
        return inc

    def update_status(self, incident_id: str, engineer: str, update: str) -> Incident:
        """Add a status update to the incident timeline."""
        inc = self._get(incident_id)
        inc.add_event(engineer, "status_update", update)
        return inc

    def resolve(self, incident_id: str, engineer: str, summary: str = "") -> Incident:
        """Mark an incident resolved and record resolution summary."""
        inc = self._get(incident_id)
        inc.status = IncidentStatus.RESOLVED
        inc.resolved_at = datetime.utcnow()
        inc.add_event(engineer, "resolved", summary)
        return inc

    def generate_postmortem_outline(self, incident_id: str) -> str:
        """Generate a structured postmortem draft from the incident timeline."""
        inc = self._get(incident_id)
        duration = f"{inc.duration_minutes:.0f} minutes" if inc.duration_minutes else "ongoing"
        mtta = f"{inc.time_to_acknowledge_minutes:.0f} min" if inc.time_to_acknowledge_minutes else "N/A"

        timeline_md = "\n".join(f"- {e}" for e in inc.timeline)

        return f"""# Postmortem: {inc.title}

**Incident ID**: {inc.id}
**Severity**: {inc.severity.name}
**Date**: {inc.created_at.strftime('%Y-%m-%d')}
**Duration**: {duration}
**MTTA**: {mtta}
**Commander**: {inc.commander or 'TBD'}
**Affected Services**: {', '.join(inc.affected_services) or 'TBD'}

## Executive Summary

[2-3 sentence summary of what happened and customer impact]

## Timeline

{timeline_md}

## Root Cause Analysis

### What happened?
[Describe the technical cause]

### Why did it happen? (5 Whys)
1. Why: [...]
2. Why: [...]
3. Why: [...]
4. Why: [...]
5. Root cause: [...]

## Impact

- **Customer impact**: [Description]
- **Affected requests**: [Count or percentage]
- **SLO impact**: [Error budget consumed]

## What Went Well

- [...]

## What Went Poorly

- [...]

## Action Items

| Action | Owner | Due | Priority |
|--------|-------|-----|----------|
| [Immediate fix] | [Name] | [Date] | P0 |
| [Monitoring improvement] | [Name] | [Date] | P1 |
| [Long-term prevention] | [Name] | [Date] | P2 |
"""

    def list_active(self) -> list[Incident]:
        return [inc for inc in self._incidents.values() if inc.is_active()]

    def get_metrics(self) -> dict:
        """Return MTTA/MTTR metrics across all resolved incidents."""
        resolved = [i for i in self._incidents.values() if i.status == IncidentStatus.RESOLVED]
        if not resolved:
            return {"total": 0, "resolved": 0}

        mttrs = [i.duration_minutes for i in resolved if i.duration_minutes]
        mttas = [i.time_to_acknowledge_minutes for i in resolved if i.time_to_acknowledge_minutes]

        return {
            "total": len(self._incidents),
            "resolved": len(resolved),
            "mean_mttr_minutes": sum(mttrs) / len(mttrs) if mttrs else None,
            "mean_mtta_minutes": sum(mttas) / len(mttas) if mttas else None,
        }

    def _get(self, incident_id: str) -> Incident:
        if incident_id not in self._incidents:
            raise KeyError(f"Incident {incident_id} not found")
        return self._incidents[incident_id]
