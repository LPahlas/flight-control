from __future__ import annotations

import html
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
FIGURES = ROOT / "results" / "figures"
COLORS = {
    "user": "#2864a5",
    "search": "#258074",
    "booking": "#c87500",
    "durable": "#32804a",
    "operations": "#7650a1",
    "neutral": "#626b75",
}


def label(text: str, x: int, y: int, *, size: int = 16, weight: str = "normal") -> str:
    return (
        f'<text x="{x}" y="{y}" text-anchor="middle" font-family="Arial, sans-serif" '
        f'font-size="{size}" font-weight="{weight}" fill="#18212b">'
        f"{html.escape(text)}</text>"
    )


def box(
    x: int,
    y: int,
    width: int,
    height: int,
    title: str,
    subtitle: str,
    color: str,
    *,
    fill: str = "white",
) -> str:
    title_y = y + (height // 2) - (4 if subtitle else 0)
    parts = [
        f'<rect x="{x}" y="{y}" width="{width}" height="{height}" rx="14" '
        f'fill="{fill}" stroke="{color}" stroke-width="3"/>',
        label(title, x + width // 2, title_y, size=17, weight="bold"),
    ]
    if subtitle:
        parts.append(label(subtitle, x + width // 2, title_y + 24, size=13))
    return "\n".join(parts)


def arrow(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    text: str,
    color: str,
    *,
    dashed: bool = False,
    text_y: int | None = None,
) -> str:
    dash = ' stroke-dasharray="8 7"' if dashed else ""
    middle_x = (x1 + x2) // 2
    middle_y = text_y if text_y is not None else (y1 + y2) // 2 - 9
    parts = [
        f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}" '
        f'stroke-width="3" marker-end="url(#arrow-{color[1:]})"{dash}/>'
    ]
    if text:
        parts.append(
            f'<text x="{middle_x}" y="{middle_y}" text-anchor="middle" '
            f'font-family="Arial, sans-serif" font-size="12" fill="{color}" '
            f'stroke="white" stroke-width="5" paint-order="stroke">{html.escape(text)}</text>'
        )
    return "\n".join(parts)


def document(width: int, height: int, title: str, subtitle: str, body: list[str]) -> str:
    markers = "\n".join(
        f'<marker id="arrow-{color[1:]}" viewBox="0 0 10 10" refX="8" refY="5" '
        f'markerWidth="8" markerHeight="8" orient="auto-start-reverse">'
        f'<path d="M 0 0 L 10 5 L 0 10 z" fill="{color}"/></marker>'
        for color in COLORS.values()
    )
    return "\n".join(
        [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
            f'viewBox="0 0 {width} {height}">',
            "<defs>",
            markers,
            "</defs>",
            '<rect width="100%" height="100%" fill="#ffffff"/>',
            label(title, width // 2, 36, size=24, weight="bold"),
            label(subtitle, width // 2, 62, size=14),
            *body,
            "</svg>",
            "",
        ]
    )


def architecture_diagram() -> str:
    body = [
        box(45, 105, 190, 72, "Traveler", "Browser", COLORS["user"], fill="#e7f0ff"),
        box(45, 260, 190, 76, "Flight Control", "Grader traffic", COLORS["user"], fill="#e7f0ff"),
        box(45, 535, 190, 76, "Instructor view", "Separate dashboard", COLORS["neutral"], fill="#f1f2f4"),
        box(315, 205, 220, 92, "API coordinator", "Search and booking API", COLORS["user"], fill="#f5f9ff"),
        box(600, 90, 215, 84, "Catalog router", "Routes by flight year", COLORS["search"], fill="#e2f5f4"),
        box(900, 45, 220, 82, "Catalog shard A", "2027 flights", COLORS["search"], fill="#e2f5f4"),
        box(900, 165, 220, 82, "Catalog shard B", "2028 flights", COLORS["search"], fill="#e2f5f4"),
        box(600, 360, 240, 92, "Booking primary", "Authoritative seat locks", COLORS["booking"], fill="#fff0d9"),
        box(930, 360, 250, 92, "Synchronous standby", "Full booking database copy", COLORS["durable"], fill="#e5f4e8"),
        box(600, 545, 240, 76, "Primary data volume", "Survives container restart", COLORS["durable"], fill="#f2faf3"),
        box(930, 545, 250, 76, "Standby data volume", "Survives container restart", COLORS["durable"], fill="#f2faf3"),
        box(315, 545, 220, 76, "Catalog scaler", "CPU and RAM rules", COLORS["operations"], fill="#f0e9fa"),
        box(45, 690, 1135, 48, "Key distinction: catalog shards split search records; the booking standby is a full replica, not a shard.", "", COLORS["neutral"], fill="#f7f8fa"),
        arrow(235, 133, 315, 235, "search / booking", COLORS["user"], text_y=171),
        arrow(235, 295, 315, 260, "grader checks", COLORS["user"], text_y=278),
        arrow(315, 270, 235, 555, "scores", COLORS["neutral"], dashed=True, text_y=410),
        arrow(535, 230, 600, 132, "search", COLORS["search"], text_y=174),
        arrow(815, 118, 900, 86, "year-routed reads", COLORS["search"], text_y=91),
        arrow(815, 145, 900, 205, "year-boundary reads", COLORS["search"], text_y=183),
        arrow(900, 112, 815, 156, "schedule rows", COLORS["search"], text_y=147),
        arrow(900, 204, 815, 164, "schedule rows", COLORS["search"], text_y=198),
        arrow(535, 273, 600, 400, "hold / book / cancel", COLORS["booking"], text_y=345),
        arrow(840, 406, 930, 406, "synchronous WAL", COLORS["durable"], text_y=392),
        arrow(715, 452, 715, 545, "primary storage", COLORS["durable"], text_y=501),
        arrow(1055, 452, 1055, 545, "standby storage", COLORS["durable"], text_y=501),
        arrow(535, 580, 600, 580, "scale / rebalance", COLORS["operations"], text_y=566),
    ]
    return document(
        1225,
        780,
        "Flight Control airline: high-level architecture",
        "Search is partitioned; seat-changing transactions use one booking authority",
        body,
    )


def sequence_diagram() -> str:
    participants = [
        (90, "Traveler"),
        (340, "API coordinator"),
        (590, "Catalog router"),
        (840, "Catalog shards"),
        (1090, "Booking primary"),
        (1340, "Sync standby"),
    ]
    body: list[str] = []
    for x, name in participants:
        body.append(box(x - 88, 88, 176, 54, name, "", COLORS["neutral"], fill="#f7f8fa"))
        body.append(
            f'<line x1="{x}" y1="142" x2="{x}" y2="835" stroke="#aab2bb" '
            'stroke-width="2" stroke-dasharray="6 8"/>'
        )
    actions = [
        (190, 90, 340, "Search route and date", "user"),
        (245, 340, 590, "Route by flight year", "search"),
        (300, 590, 840, "Read first legs and connection candidates", "search"),
        (355, 840, 590, "Return matching schedule rows", "search"),
        (410, 590, 340, "Assemble valid itineraries", "search"),
        (465, 340, 1090, "Read seat availability", "booking"),
        (520, 1090, 340, "Return current seat counts", "booking"),
        (575, 340, 90, "Show itinerary choices", "user"),
        (650, 90, 340, "Request a temporary hold", "user"),
        (705, 340, 1090, "Lock flight rows; check remaining seats", "booking"),
        (760, 1090, 1340, "Stream transaction log and wait", "durable"),
        (815, 1340, 1090, "Acknowledge durable write", "durable"),
        (870, 1090, 340, "Commit hold and confirm", "booking"),
        (925, 90, 340, "Confirm payment and book", "user"),
        (980, 340, 1090, "Write all booking legs in one transaction", "booking"),
        (1035, 1090, 1340, "Replicate committed changes", "durable"),
        (1090, 1340, 1090, "Acknowledge synchronous commit", "durable"),
        (1145, 1090, 90, "Return booking confirmation", "user"),
    ]
    for y, start, end, text, kind in actions:
        color = COLORS[kind]
        body.append(
            arrow(start, y, end, y, text, color, text_y=y - 8)
        )
    body.append(
        label(
            "Cancellation follows the same primary transaction path; shard nodes never accept booking writes.",
            720,
            1210,
            size=15,
        )
    )
    return document(
        1440,
        1260,
        "API sequence: search, hold, and booking",
        "Read routing uses catalog shards; seat changes commit through the primary and synchronous standby",
        body,
    )


def main() -> None:
    FIGURES.mkdir(parents=True, exist_ok=True)
    (FIGURES / "architecture.svg").write_text(
        architecture_diagram(), encoding="utf-8"
    )
    (FIGURES / "api-sequence.svg").write_text(
        sequence_diagram(), encoding="utf-8"
    )
    print(f"Generated architecture and API sequence diagrams in {FIGURES}")


if __name__ == "__main__":
    main()
