from typing import Any, Dict, List


def analyze_session_quality(session: Dict[str, Any]) -> Dict[str, Any]:
    messages = session.get("messages", [])
    if not isinstance(messages, list):
        messages = []

    lead = session.get("lead", {})
    if not isinstance(lead, dict):
        lead = {}

    lead_capture = session.get("lead_capture", {})
    if not isinstance(lead_capture, dict):
        lead_capture = {}

    issues: List[Dict[str, Any]] = []
    suggestions: List[str] = []

    frustration_terms = [
        "already told you",
        "just told you",
        "you asked already",
        "why are you asking",
        "again?",
    ]

    user_texts = [str(m.get("text", "")).lower() for m in messages if m.get("role") == "user"]
    assistant_texts = [str(m.get("text", "")) for m in messages if m.get("role") == "assistant"]

    if any(any(term in t for term in frustration_terms) for t in user_texts):
        issues.append(
            {
                "code": "user_frustration_detected",
                "severity": "medium",
                "detail": "User frustration phrase detected in conversation.",
            }
        )
        suggestions.append("Add acknowledgment + clarification response when frustration is detected.")

    if assistant_texts:
        norm = [t.strip().lower() for t in assistant_texts if t.strip()]
        for idx in range(1, len(norm)):
            if norm[idx] and norm[idx] == norm[idx - 1]:
                issues.append(
                    {
                        "code": "repeated_assistant_message",
                        "severity": "low",
                        "detail": "Assistant repeated the exact same message consecutively.",
                    }
                )
                suggestions.append("Add duplicate-response guard when re-asking lead fields.")
                break

    if lead and not lead_capture.get("lead_delivery_sent", False):
        attempts = int(lead_capture.get("lead_delivery_attempts", 0))
        last_error = lead_capture.get("lead_delivery_last_error")
        issues.append(
            {
                "code": "lead_not_delivered",
                "severity": "high",
                "detail": f"Lead captured but not delivered. attempts={attempts}, last_error={last_error}",
            }
        )
        suggestions.append("Check webhook URL/secret and inspect delivery logs.")

    if any("sorry" in t.lower() and "trouble" in t.lower() for t in assistant_texts):
        issues.append(
            {
                "code": "assistant_error_fallback",
                "severity": "medium",
                "detail": "Assistant returned a fallback error message during conversation.",
            }
        )
        suggestions.append("Investigate LLM/network exceptions and add retry/fallback policies.")

    score = 100
    for issue in issues:
        sev = issue["severity"]
        if sev == "high":
            score -= 30
        elif sev == "medium":
            score -= 15
        else:
            score -= 8
    score = max(0, score)

    # Keep suggestions unique while preserving order.
    seen = set()
    uniq_suggestions: List[str] = []
    for s in suggestions:
        if s not in seen:
            seen.add(s)
            uniq_suggestions.append(s)

    summary = "healthy" if score >= 85 else "needs_attention" if score >= 60 else "poor"
    return {
        "quality_score": score,
        "summary": summary,
        "issues": issues,
        "suggestions": uniq_suggestions,
        "message_count": len(messages),
    }
