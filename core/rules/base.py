from core.models import DEFAULT_SEVERITY, ExceptionCode, Finding


def finding(
    code: ExceptionCode,
    message: str,
    line_no: int | None = None,
    expected: str | None = None,
    actual: str | None = None,
) -> Finding:
    return Finding(
        code=code,
        severity=DEFAULT_SEVERITY[code],
        line_no=line_no,
        expected=expected,
        actual=actual,
        message=message,
        source="RULES",
    )
