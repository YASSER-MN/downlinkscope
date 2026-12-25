#!/usr/bin/env python3
"""figures.py - the figures of the report, from data/*/points.csv, data/*/limits.csv and data/prediction-*.csv.

Usage: figures.py [NAME...] [--data data] [--output figures]
NAME: delay, limits, loss, load, settings. Without a name: each figure that has its data.
The text of the figures is French, like the report. Lines and bands are the published
predictions, points are measurements.

Requirements: matplotlib (bench/requirements.lock)
"""

import argparse
import collections
import csv
import pathlib
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

BLUE, ORANGE, GREEN = "#257de0", "#f47230", "#00b894"  # RX1, RX2 (SF12), RX2 at SF9
TEXT, SECOND, GRID, WHITE = "#191919", "#666666", "#e4e4e4", "#ffffff"
WIDTH = 16 / 2.54  # width of the text of the report, in inches
# One hop over a geostationary satellite, one direction (RFC 2488, section 2).
SATELLITE_MS = (239.6, 279.0)
STYLE = {
    "font.family": "sans-serif", "font.sans-serif": ["Arial", "Liberation Sans", "DejaVu Sans"], "font.size": 8.5,
    "text.color": TEXT, "axes.labelcolor": TEXT, "axes.edgecolor": "#bbbbbb", "axes.linewidth": 0.7,
    "axes.spines.top": False, "axes.spines.right": False, "axes.axisbelow": True, "axes.titlesize": 8.5,
    "axes.titlelocation": "left", "axes.titleweight": "bold", "xtick.color": SECOND, "ytick.color": SECOND,
    "xtick.major.width": 0.7, "ytick.major.width": 0, "grid.color": GRID, "grid.linewidth": 0.6,
    "lines.linewidth": 1.6, "lines.solid_capstyle": "round", "pdf.fonttype": 42, "svg.hashsalt": "downlinkscope",
}  # fmt: skip


def read(path: pathlib.Path) -> list[dict]:
    with path.open(newline="", encoding="ascii") as handle:
        return list(csv.DictReader(handle))


def french(value: float, decimals: int = 0) -> str:
    return f"{value:,.{decimals}f}".replace(",", "\u00a0").replace(".", ",")


def points(data: pathlib.Path, name: str, quantity: str) -> list[dict[str, float]]:
    """The lines of points.csv with this quantity, as numbers."""
    rows = [row for row in read(data / name / "points.csv") if row["quantity"] == quantity]
    return [{key: float(value) for key, value in row.items() if key != "quantity" and value} for row in rows]


def measured(ax, x, rows, color, size=4.6, errors=True):
    """Points with a white ring, and the Wilson interval at 95 %."""
    y = [row["mean_pct"] for row in rows]
    if errors:
        low = [max(0, a - row["wilson_low_pct"]) for a, row in zip(y, rows, strict=True)]
        high = [max(0, row["wilson_high_pct"] - a) for a, row in zip(y, rows, strict=True)]
        ax.errorbar(x, y, yerr=[low, high], fmt="none", ecolor=color, elinewidth=0.9, zorder=4)
    ax.plot(x, y, "o", ms=size, mfc=color, mec=WHITE, mew=0.9, zorder=5, clip_on=False)


def add_key(ax, **place):
    """What a line and a point are, the same in each figure."""
    ax.plot([], [], color=SECOND, label="prédiction publiée")
    ax.plot([], [], "o", ms=4.6, color=SECOND, label="mesure")
    ax.legend(frameon=False, ncols=2, handlelength=1.5, columnspacing=1.2, borderaxespad=0, fontsize=7.5, **place)


def percent_axis(ax, label=""):
    ax.set_ylim(0, 100)
    ax.set_yticks(range(0, 101, 25), [f"{value}\u00a0%" for value in range(0, 101, 25)])
    ax.grid(axis="y")
    ax.set_ylabel(label)


def curve(data: pathlib.Path, name: str, column: str) -> tuple[list[float], list[float]]:
    rows = read(data / f"prediction-{name}.csv")
    return [float(row["delay_ms"]) for row in rows], [float(row[column]) for row in rows]


# --- Figures --------------------------------------------------------------


def delay(data: pathlib.Path):
    """E1 above E7: what becomes of the messages, for each delay."""
    figure, axes = plt.subplots(2, 1, figsize=(WIDTH, 4.5), sharex=True, layout="constrained")
    titles = ("a) Réglage par défaut : RX1, puis RX2 après un refus", "b) Un seul réglage changé : RX2 seulement")
    for ax, name, title in zip(axes, ("e1", "e7"), titles, strict=True):
        x, rx1 = curve(data, name, "rx1_pct")
        lost = curve(data, name, "lost_pct")[1]
        total = [100 - value for value in lost]
        ax.fill_between(x, 0, rx1, color=BLUE, alpha=0.16, lw=0)
        ax.fill_between(x, rx1, total, color=ORANGE, alpha=0.16, lw=0)
        ax.axvspan(*SATELLITE_MS, color=SECOND, alpha=0.13, lw=0)
        coarse = 50 if name == "e1" else 100
        for quantity, line, color in (("in_time", total, ORANGE), ("RX1", rx1, BLUE)):
            if max(line) > 0:
                ax.plot(x, line, color=color, zorder=3)
                rows = [row for row in points(data, name, quantity) if row["delay_ms"] % coarse == 0]
                measured(ax, [row["delay_ms"] for row in rows], rows, color, errors=False)
        limits = {row["window"]: float(row["limit_ms"]) for row in read(data / name / "limits.csv")}
        for window, value in limits.items():
            ax.annotate(f"{french(value)}\u00a0ms", (value, 50), xytext=(5, 0), textcoords="offset points", va="center",
                        fontweight="bold", bbox={"fc": WHITE, "ec": "none", "pad": 1, "alpha": 0.8}, zorder=6)  # fmt: skip
        first = limits.get("RX1", 0)
        last = limits["in_time"]
        if first:
            ax.text(first * 0.39, 50, "livrés en RX1", ha="center", va="center")
        ax.text((first + last) / 2 if first else last * 0.65, 80 if first else 50, "livrés\nen RX2" if first else "livrés en RX2",
                ha="center", va="center")  # fmt: skip
        ax.text((last + 1000) / 2, 25, "perdus", ha="center", va="center")
        ax.set_title(title)
        percent_axis(ax, "part des messages")
        ax.set_xlim(0, 1000)
        ax.text(sum(SATELLITE_MS) / 2, 50, "satellite géostationnaire", rotation=90, ha="center", va="center", fontsize=7.5)
    add_key(axes[0], loc="lower right", bbox_to_anchor=(1, 1.0))
    axes[1].set_xticks(range(0, 1001, 100), [french(value) for value in range(0, 1001, 100)])
    axes[1].set_xlabel("délai de la liaison dans un sens, en ms")
    return figure


def limits(data: pathlib.Path):
    """The zones around the limits: published prediction and measurement."""
    zones = [
        ("e1", "RX1", "a) RX1, R = 1 s", BLUE), ("e1", "in_time", "b) RX1 ou RX2, R = 1 s", ORANGE),
        ("e7", "in_time", "c) RX2 seulement, R = 1 s", ORANGE), ("e4", "RX1", "d) RX1, R = 5 s", BLUE),
    ]  # fmt: skip
    figure, axes = plt.subplots(2, 2, figsize=(WIDTH, 5.0), sharey=True, layout="constrained")
    for ax, (name, window, title, color) in zip(axes.flat, zones, strict=True):
        limit = next(row for row in read(data / name / "limits.csv") if row["window"] == window)
        rows = points(data, name, window)
        centre = float(limit["predicted_ms"])
        near = [row for row in rows if abs(row["delay_ms"] - centre) <= 21]
        column = "rx1" if window == "RX1" else "rx2"
        x, low = curve(data, name, f"{column}_low_pct")
        high, middle = curve(data, name, f"{column}_high_pct")[1], curve(data, name, f"{column}_pct")[1]
        if name == "e1" and window == "in_time":  # below, RX1 and RX2 are together 100 %
            keep = [index for index, value in enumerate(x) if value > 350]
            x, low, high, middle = ([values[index] for index in keep] for values in (x, low, high, middle))
        ax.fill_between(x, low, high, color=color, alpha=0.16, lw=0)
        ax.plot(x, middle, color=color, zorder=3)
        measured(ax, [row["delay_ms"] for row in near], near, color)
        ax.axhline(50, color=SECOND, lw=1.1, ls=(0, (6, 4)), zorder=2)
        numbers = [[french(float(limit[key]), 1) for key in keys] for keys in (
            ("predicted_ms", "predicted_low_ms", "predicted_high_ms"), ("limit_ms", "limit_low_ms", "limit_high_ms"))]  # fmt: skip
        for place, word, (value, start, end) in zip((0.31, 0.13), ("prédit", "mesuré"), numbers, strict=True):
            ax.text(0.03, place, f"{word}\n{value}\u00a0ms [{start}\u00a0; {end}]", transform=ax.transAxes, va="center",
                    fontweight="bold" if word == "mesuré" else "normal", fontsize=7.5, linespacing=1.25)  # fmt: skip
        ax.set_xlim(centre - 21, centre + 21)
        ax.set_title(title)
        percent_axis(ax)
    for ax in axes[1]:
        ax.set_xlabel("délai de la liaison dans un sens, en ms")
    for ax in axes[:, 0]:
        ax.set_ylabel("ordres arrivés à temps")
    add_key(axes[0, 1], loc="lower right", bbox_to_anchor=(1, 1.09))
    return figure


def loss(data: pathlib.Path):
    """E2: each crossing of the link can lose the exchange."""
    figure, ax = plt.subplots(figsize=(WIDTH, 2.9), layout="constrained")
    steps = [value / 10 for value in range(0, 101)]
    for delay_ms, window, power, color in ((100, "RX1", 2, BLUE), (380, "RX2", 4, ORANGE)):
        ax.plot(steps, [100 * (1 - value / 100) ** power for value in steps], color=color, zorder=3)
        rows = [row for row in points(data, "e2", window) if row["delay_ms"] == delay_ms]
        measured(ax, [row["loss_pct"] for row in rows], rows, color)
        ax.annotate(f"d = {delay_ms} ms : réponse en {window},\nla liaison est traversée {power} fois", (10, 100 * 0.9**power),
                    xytext=(9, 0), textcoords="offset points", va="center", annotation_clip=False)  # fmt: skip
    ax.set_xlim(0, 10)
    percent_axis(ax, "réponses acceptées")
    ax.set_ylim(50, 100)
    ax.set_yticks(range(50, 101, 10), [f"{value}\u00a0%" for value in range(50, 101, 10)])
    ax.set_xticks((0, 1, 5, 10), ["0", "1", "5", "10"])
    ax.set_xlabel("pertes de la liaison dans chaque sens, en %")
    add_key(ax, loc="lower left", bbox_to_anchor=(0.03, 0.05))
    return figure


def load(data: pathlib.Path):
    """E3 and E8: the part of the answers that the radio transmits."""
    settings = {(0, 12): ("RX2 à SF12 (défaut)", ORANGE), (1, 12): ("sans RX2", BLUE), (0, 9): ("RX2 à SF9", GREEN)}
    lines = collections.defaultdict(list)
    for row in read(data / "prediction-load-curves.csv"):
        key = (int(row["delay_ms"]), int(row["rx_window"]), int(row["rx2_sf"]))
        lines[key].append((int(row["devices"]), float(row["transmitted_pct"])))
    rows = [row for name in ("e3", "e8") for row in points(data, name, "transmitted")]
    figure, axes = plt.subplots(1, 2, figsize=(WIDTH, 3.0), sharey=True, layout="constrained")
    for ax, delay_ms, title in zip(axes, (100, 380), ("a) d = 100 ms", "b) d = 380 ms"), strict=True):
        for (window, factor), (label, color) in settings.items():
            line = lines.get((delay_ms, window, factor))
            if not line:
                continue
            x, y = zip(*line, strict=True)
            ax.plot(x, y, color=color, zorder=3)
            found = [row for row in rows if (row["delay_ms"], row["rx_window"], row["rx2_sf"]) == (delay_ms, window, factor)]
            measured(ax, [row["devices"] for row in found], found, color)
            ax.annotate(label, (x[-1], y[-1]), xytext=(7, 0), textcoords="offset points", va="center", annotation_clip=False)
        ax.set_title(title)
        ax.set_xlim(0, 50)
        ax.set_xticks((1, 10, 20, 30, 40, 50))
        ax.set_xlabel("nombre de capteurs (un message par 20 s)")
        percent_axis(ax, "réponses émises par la radio" if delay_ms == 100 else "")
    add_key(axes[0], loc="lower left", bbox_to_anchor=(0.03, 0.05))
    return figure


def settings(data: pathlib.Path):
    """E1, E9, E10, E7 and E4: the measured limit for each setting of the server."""
    rows = [
        ("e1", "Réglage par défaut"), ("e9", "Délai RX1 de 5 s,\ndans le capteur seulement"), ("e10", "Déduplication de 50 ms"),
        ("e7", "RX2 seulement"), ("e4", "Délai RX1 de 5 s, dans\nla région et le capteur"),
    ]  # fmt: skip
    figure, ax = plt.subplots(figsize=(WIDTH, 2.5), layout="constrained")
    behind = {"facecolor": WHITE, "edgecolor": "none", "pad": 0.8}  # the grid does not cross a text
    for place, (name, _) in enumerate(rows):
        found = {row["window"]: float(row["limit_ms"]) for row in read(data / name / "limits.csv")}
        rx1, total = found.get("RX1", 0), found["in_time"]
        text = f"{french(total)}\u00a0ms"
        ax.barh(place, rx1, height=0.42, color=BLUE, zorder=3)
        if total - rx1 > 1:  # RX2 helps. A small space separates the two parts.
            left = rx1 + 8 if rx1 else 0
            ax.barh(place, total - left, left=left, height=0.42, color=ORANGE, zorder=3)
            text += f" (RX1 : {french(rx1)}\u00a0ms)" if rx1 else ""
        ax.text(total + 22, place, text, va="center", color=TEXT, fontsize=8, bbox=behind)
    ax.axvspan(*SATELLITE_MS, color=SECOND, alpha=0.22, lw=0, zorder=4)
    ax.text(SATELLITE_MS[1] + 16, -0.62, "liaison par satellite géostationnaire", color=SECOND, fontsize=7.5, va="center", bbox=behind)
    ax.set_yticks(range(len(rows)), [text for _, text in rows])
    ax.tick_params(axis="y", labelcolor=TEXT, length=0)
    ax.set_ylim(len(rows) - 0.5, -0.9)
    ax.set_xlim(0, 2600)
    ax.set_xticks(range(0, 2501, 500), [french(value) for value in range(0, 2501, 500)])
    ax.grid(axis="x")
    ax.spines["left"].set_visible(False)
    ax.set_xlabel("délai maximal de la liaison dans un sens, en ms")
    for color, label in ((BLUE, "réponse en RX1"), (ORANGE, "réponse en RX2")):
        ax.barh([0], [0], color=color, label=label)
    ax.legend(frameon=False, loc="upper right", bbox_to_anchor=(1, 0.93), fontsize=7.5, handlelength=1, handleheight=0.8)
    return figure


FIGURES = {"delay": delay, "limits": limits, "loss": loss, "load": load, "settings": settings}


def main() -> int:
    parser = argparse.ArgumentParser(description="Figures of the report")
    parser.add_argument("names", nargs="*", metavar="NAME", help=f"{', '.join(FIGURES)} (default: all)")
    parser.add_argument("--data", type=pathlib.Path, default=pathlib.Path("data"))
    parser.add_argument("--output", type=pathlib.Path, default=pathlib.Path("figures"))
    args = parser.parse_args()
    unknown = set(args.names) - set(FIGURES)
    if unknown:
        parser.error(f"unknown figure: {', '.join(sorted(unknown))}")
    args.output.mkdir(exist_ok=True)
    plt.rcParams.update(STYLE)
    missing = []
    for name in args.names or FIGURES:
        try:
            figure = FIGURES[name](args.data)
        except FileNotFoundError as exc:
            missing.append(f"{name}: no {exc.filename}")
            continue
        # Without a date, equal data give equal files.
        figure.savefig(args.output / f"{name}.pdf", metadata={"CreationDate": None, "Producer": None, "Creator": None})
        figure.savefig(args.output / f"{name}.png", dpi=300, metadata={"Software": None})
        plt.close(figure)
        print(args.output / f"{name}.pdf")
    for text in missing:
        print(f"not made: {text}", file=sys.stderr)
    return 1 if args.names and missing else 0


if __name__ == "__main__":
    sys.exit(main())
