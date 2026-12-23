"""Which photos still need a person: the 'needs attention' list in the panel.

A photo needs attention when its heading comes only from the phone (compass, a typed guess, or nothing), or when an
auto-correct run left it unsure or failed. Photos with a trusted heading (clicked points, skyline, structure from
motion, auto-correct) do not.
"""
TRUSTED = ("corrected_1", "corrected_2", "skyline", "sfm", "auto_mesh", "auto_photos")


def _text(v):
    return "" if v is None or str(v) == "NULL" else str(v).strip()


def needs_attention(attrs):
    """A short reason (str) when the photo needs a person, else None."""
    if _text(attrs.get("heading_source")) in TRUSTED:
        return None
    verdict, reason = _text(attrs.get("auto_verdict")), _text(attrs.get("auto_reason"))
    if verdict == "unsure":
        return "auto-correct was unsure" + (f" ({reason})" if reason else "") + ": check it, or click points"
    if verdict == "failed":
        return "auto-correct failed" + (f" ({reason})" if reason else "") + ": click points to correct it"
    if _text(attrs.get("heading")) == "":
        return "no heading: click points to correct it"
    return "compass heading only: click points, or run auto-correct"
