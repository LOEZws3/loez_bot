"""
Безопасный вывод в HTML (фикс 29.11.2026).

Причина: `html.escape(req.get('role', '?'))` падает с
`'NoneType' object has no attribute 'replace'`, если ключ есть, но значение None.
`dict.get(key, default)` подставляет default только при ОТСУТСТВИИ ключа.

Использование: esc(value) вместо html.escape(value); esc(None) → '?'.
"""

import html


def esc(value, default: str = '?') -> str:
    """html.escape, который не падает на None."""
    if value is None:
        return html.escape(str(default))
    return html.escape(str(value))


def esc_attr(value, default: str = '?') -> str:
    """То же, но и для quote=True (например, в value="...")."""
    if value is None:
        return html.escape(str(default), quote=True)
    return html.escape(str(value), quote=True)
