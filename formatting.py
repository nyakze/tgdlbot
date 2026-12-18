"""Human-readable sizes and durations for UI strings."""

from strings import t


def _fmt_eta(seconds: float, lang: str | None = None) -> str:
    seconds = max(0, int(seconds))
    if seconds < 60:
        return t("eta_s", lang=lang, n=seconds)
    if seconds < 3600:
        return t("eta_m", lang=lang, n=round(seconds / 60))
    return t("eta_h", lang=lang, n=round(seconds / 3600 * 10) / 10)


def _fmt_bytes(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024 or unit == "TB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{int(n)} B"
        n /= 1024
    return f"{n:.1f} TB"

