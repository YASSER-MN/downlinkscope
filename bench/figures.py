#!/usr/bin/env python3
"""figures.py - the figures of the report, from data/*/points.csv, limits.csv, runs.csv, causes.csv and data/prediction-*.csv.

Usage: figures.py [NAME...] [--data data] [--output figures] [--png]
NAME: delay, limits, causes, loss, load, settings, gateways, servers, rhythm, rule. Without a name: each figure that has its data.
The text of the figures is French, like the report. Lines and bands are the published
predictions, points are measurements. A bar goes from the lowest to the highest of the five runs.

Requirements: matplotlib (bench/requirements.lock)
"""

import argparse
import collections
import csv
import pathlib
import sys

import matplotlib

from analyse import published
from rhythm import FAST_US, uplinks_of
from tts.rule import orders_of

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

BLUE, ORANGE, GREEN = "#257de0", "#f47230", "#00b894"  # RX1, RX2 (SF12), RX2 at SF9
TEXT, SECOND, GRID, WHITE = "#191919", "#666666", "#e4e4e4", "#ffffff"
WIDTH = 16 / 2.54  # width of the text of the report, in inches
# Half of the mean round trip of a LoRaWAN gateway behind a geostationary satellite, 685 ms: Stiri et al., 2026, section 3.1.
SATELLITE_MS = 342.5
M_MS = 42.5  # lead time that the gateway needs
STYLE = {
    "font.family": "DejaVu Sans", "font.size": 8.5,  # it comes with matplotlib, so each computer has it
    "text.color": TEXT, "axes.labelcolor": TEXT, "axes.edgecolor": "#bbbbbb", "axes.linewidth": 0.7,
    "axes.spines.top": False, "axes.spines.right": False, "axes.axisbelow": True, "axes.titlesize": 8.5,
    "axes.titlelocation": "left", "axes.titleweight": "bold", "xtick.color": SECOND, "ytick.color": SECOND,
    "xtick.major.width": 0.7, "ytick.major.width": 0, "grid.color": GRID, "grid.linewidth": 0.6,
    "lines.linewidth": 1.6, "lines.solid_capstyle": "round", "pdf.fonttype": 42, "pdf.compression": 0, "svg.hashsalt": "downlinkscope",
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


CLASSES = {"in_time": ("RX1", "RX2"), "accepted": ("RX1", "RX2"), "transmitted": ("RX1", "RX2")}


def extremes(data: pathlib.Path, name: str, quantity: str, row: dict[str, float]) -> tuple[float, float]:
    """The lowest and the highest rate of the runs of a point, from runs.csv."""
    keys = [key for key in ("delay_ms", "loss_pct", "devices", "rx_window", "rx2_sf") if key in row]
    rates = []
    for run in read(data / name / "runs.csv"):
        if all(float(run.get(key) or {"rx2_sf": 12}.get(key, 0)) == row[key] for key in keys):
            count = sum(int(run[column]) for column in CLASSES.get(quantity, (quantity,)))
            count -= int(run["radio_busy"]) if quantity == "transmitted" else 0
            rates.append(100 * count / int(run["uplinks"]))
    return min(rates), max(rates)


def measured(ax, x, rows, color, size=4.6, bars=None, hollow=False):
    """Points with a white ring, or hollow points for a second series. bars: (data, name, quantity), for a bar from the lowest to
    the highest run."""
    y = [row["mean_pct"] for row in rows]
    if bars:
        ends = [extremes(*bars, row) for row in rows]
        low = [max(0, a - end[0]) for a, end in zip(y, ends, strict=True)]
        high = [max(0, end[1] - a) for a, end in zip(y, ends, strict=True)]
        ax.errorbar(x, y, yerr=[low, high], fmt="none", ecolor=color, elinewidth=0.9, zorder=4)
    inside, ring = (WHITE, color) if hollow else (color, WHITE)
    ax.plot(x, y, "o", ms=size, mfc=inside, mec=ring, mew=1.2 if hollow else 0.9, zorder=5, clip_on=False)


def add_key(ax, line="prédiction publiée", **place):
    """What a line and a point are, the same in each figure."""
    ax.plot([], [], color=SECOND, label=line)
    ax.plot([], [], "o", ms=4.6, color=SECOND, label="mesure")
    ax.legend(**{"ncols": 2} | place, frameon=False, handlelength=1.5, columnspacing=1.2, borderaxespad=0, fontsize=7.5)


def percent_axis(ax, label=""):
    ax.set_ylim(0, 100)
    ax.set_yticks(range(0, 101, 25), [f"{value}\u00a0%" for value in range(0, 101, 25)])
    ax.grid(axis="y")
    ax.set_ylabel(label)


def prediction(data: pathlib.Path, name: str) -> pathlib.Path:
    """The folder with the published prediction of this campaign: there are three sets (analyse.py)."""
    return published(name, read(data / name / "runs.csv"), data)


def curve(data: pathlib.Path, name: str, column: str) -> tuple[list[float], list[float]]:
    rows = read(prediction(data, name) / f"prediction-{name}.csv")
    return [float(row["delay_ms"]) for row in rows], [float(row[column]) for row in rows]


# --- Figures --------------------------------------------------------------


def delay(data: pathlib.Path):
    """E1 above E7: what becomes of the messages, for each delay."""
    figure, axes = plt.subplots(2, 1, figsize=(WIDTH, 3.3), sharex=True, layout="constrained")
    titles = ("a) Réglage par défaut, sur le portable (E1)", "b) RX2 seulement, sur l'ordinateur de l'école (E7)")
    for ax, name, title in zip(axes, ("e1", "e7"), titles, strict=True):
        x, rx1 = curve(data, name, "rx1_pct")
        lost = curve(data, name, "lost_pct")[1]
        total = [100 - value for value in lost]
        ax.fill_between(x, 0, rx1, color=BLUE, alpha=0.16, lw=0)
        ax.fill_between(x, rx1, total, color=ORANGE, alpha=0.16, lw=0)
        coarse = 50 if name == "e1" else 100
        for quantity, line, color in (("in_time", total, ORANGE), ("RX1", rx1, BLUE)):
            if max(line) > 0:
                ax.plot(x, line, color=color, zorder=3)
                rows = [row for row in points(data, name, quantity) if row["delay_ms"] % coarse == 0]
                measured(ax, [row["delay_ms"] for row in rows], rows, color)
        limits = {row["window"]: float(row["limit_ms"]) for row in read(data / name / "limits.csv")}
        for window, value in limits.items():  # the limit of RX1 is on the left of its line: the place between the two lines is small
            height, shift, side = (25, -7, "right") if window == "RX1" else (50, 5, "left")
            ax.annotate(f"{french(value)}\u00a0ms", (value, height), xytext=(shift, 0), textcoords="offset points", va="center", ha=side,
                        fontweight="bold", bbox={"fc": WHITE, "ec": "none", "pad": 1, "alpha": 0.8}, zorder=6)  # fmt: skip
        first = limits.get("RX1", 0)
        last = limits["in_time"]
        if first:
            ax.text(first * 0.39, 50, "acceptés en RX1", ha="center", va="center")
        ax.text((first + last) / 2 + 14 if first else last * 0.7, 80 if first else 50, "RX2" if first else "acceptés en RX2",
                ha="center", va="center")  # fmt: skip
        ax.text((last + 1000) / 2, 25, "perdus", ha="center", va="center")
        ax.set_title(title)
        percent_axis(ax, "part des messages")
        ax.set_xlim(0, 1000)
    axes[1].axvline(SATELLITE_MS, color=SECOND, lw=0.9, ls=(0, (3, 3)), zorder=2)
    axes[1].text(SATELLITE_MS + 9, 24, "liaison par satellite\n(Stiri et al., 2026)", va="center", fontsize=7.5, linespacing=1.1)
    add_key(axes[0], loc="center right", bbox_to_anchor=(1, 0.62))
    axes[1].set_xticks(range(0, 1001, 100), [french(value) for value in range(0, 1001, 100)])
    axes[1].set_xlabel("délai de la liaison dans un sens, en ms")
    return figure


def zone(ax, data: pathlib.Path, name: str, window: str, color: str) -> dict[str, str]:
    """One limit of one experiment: the published prediction as a line with its band, and the runs as points."""
    limit = next(row for row in read(data / name / "limits.csv") if row["window"] == window)
    centre = float(limit["predicted_ms"])
    near = [row for row in points(data, name, window) if abs(row["delay_ms"] - centre) <= 21]
    column = "rx1" if window == "RX1" else "rx2"
    x, low = curve(data, name, f"{column}_low_pct")
    high, middle = curve(data, name, f"{column}_high_pct")[1], curve(data, name, f"{column}_pct")[1]
    if name in ("e1", "e20") and window == "in_time":  # below, RX1 and RX2 are together 100 %
        keep = [index for index, value in enumerate(x) if value > 350]
        x, low, high, middle = ([values[index] for index in keep] for values in (x, low, high, middle))
    ax.fill_between(x, low, high, color=color, alpha=0.16, lw=0)
    ax.plot(x, middle, color=color, zorder=3)
    measured(ax, [row["delay_ms"] for row in near], near, color, bars=(data, name, window),
             hollow=float(limit["p_ms"]) < FAST_MS)  # fmt: skip
    return limit


FAST_MS = 330  # p is 342 ms in E1, and 311 to 315 ms in the later experiments: below, the points are hollow


def limits(data: pathlib.Path):
    """The zones around the limits: published prediction and measurement. E1 and E20 are together: only the time p of the server is
    different. The prediction of E4 has the old p, so the limit of the equation with the measured p is there too."""
    zones = [
        ("e1", "RX1", "a) RX1, R = 1 s (E1, E20)", BLUE), ("e1", "in_time", "b) RX1 ou RX2, R = 1 s (E1, E20)", ORANGE),
        ("e7", "in_time", "c) RX2 seulement, R = 1 s (E7)", ORANGE), ("e4", "RX1", "d) RX1, R = 5 s (E4)", BLUE),
    ]  # fmt: skip
    figure, axes = plt.subplots(2, 2, figsize=(WIDTH, 3.75), sharey=True, layout="constrained")
    speeds = collections.defaultdict(set)
    for ax, (name, window, title, color) in zip(axes.flat, zones, strict=True):
        names = [name, "e20"] if name == "e1" and (data / "e20" / "limits.csv").exists() else [name]
        rows = [zone(ax, data, one, window, color) for one in names]
        for row in rows:
            speeds[float(row["p_ms"]) < FAST_MS].add(float(row["p_ms"]))
        ax.set_xlim(min(float(row["predicted_ms"]) for row in rows) - 21, max(float(row["predicted_ms"]) for row in rows) + 21)
        for row, (x, y, side) in zip(rows, ((0.03, 0.05, "left"), (0.99, 0.70, "right")), strict=False):
            p, predicted, value = french(float(row["p_ms"])), french(float(row["predicted_ms"]), 1), french(float(row["limit_ms"]), 1)
            lines = f"p = {p}\u00a0ms\nprédit\u00a0: {predicted}\u00a0ms\nmesuré\u00a0: {value}\u00a0ms"
            if row["as_predicted"] == "0" and row["equation_confirmed"] == "1":  # only the value of p was wrong in the prediction
                lines = f"prédit avec l’ancien p\u00a0:\n{predicted}\u00a0ms\nmesuré, p = {p}\u00a0ms\u00a0:\n{value}\u00a0ms"
                ax.axvline(float(row["equation_ms"]), color=TEXT, lw=1.1, ls=(0, (1, 1.6)), zorder=2)
                ax.text(float(row["equation_ms"]) - 0.8, 82, "équation,\np mesuré", ha="right", va="top", fontsize=7, linespacing=1.3)
            ax.text(x, y, lines, transform=ax.transAxes, ha=side, fontsize=7, linespacing=1.3)
        ax.axhline(50, color=SECOND, lw=1.1, ls=(0, (6, 4)), zorder=2)
        ax.set_title(title)
        percent_axis(ax)
    for ax in axes[1]:
        ax.set_xlabel("délai de la liaison dans un sens, en ms")
    for ax in axes[:, 0]:
        ax.set_ylabel("ordres arrivés à temps")
    key = [plt.Line2D([], [], color=SECOND, label="prédiction publiée"), plt.Rectangle((0, 0), 1, 1, fc=SECOND, alpha=0.25, lw=0, label="son intervalle")]
    for fast in sorted(speeds):
        low, high = french(min(speeds[fast])), french(max(speeds[fast]))
        time = f"p = {low}" if low == high else f"p de {low} à {high}"
        key.append(plt.Line2D([], [], ls="", marker="o", ms=4.6, mfc=WHITE if fast else SECOND, mec=SECOND if fast else WHITE, mew=1.2 if fast else 0.9,
                              label=f"mesure, {time}\u00a0ms"))  # fmt: skip
    figure.legend(handles=key, ncols=4, loc="outside upper right", frameon=False, handlelength=1.5, columnspacing=1.2, borderaxespad=0, fontsize=7.5)
    return figure


def loss(data: pathlib.Path):
    """E2 and E22: the accepted answers on a link that loses packets, for the two places of the bridge."""
    figure, (left, right) = plt.subplots(1, 2, figsize=(WIDTH, 2.75), sharey=True, layout="constrained")
    steps = [value / 10 for value in range(0, 101)]
    for delay_ms, window, power, color in ((100, "RX1", 2, BLUE), (380, "RX2", 4, ORANGE)):
        left.plot(steps, [100 * (1 - value / 100) ** power for value in steps], color=color, zorder=3)
        rows = [row for row in points(data, "e2", window) if row["delay_ms"] == delay_ms]
        measured(left, [row["loss_pct"] for row in rows], rows, color, bars=(data, "e2", window))
        left.annotate(f"d = {delay_ms} ms", (10, 100 * 0.9**power), xytext=(8, 0), textcoords="offset points", va="center", annotation_clip=False)
    left.set_title("a) Pont du côté du serveur (E2)")
    # Without an equation for TCP, the prediction has three rates for each delay, and their range. Without losses, no answer is lost (E13).
    # All the answers use RX2 at 380 and at 600 ms, so the two have the same color.
    forecast = read(data / "prediction-e22.csv")
    for delay_ms, color, dashed in ((100, BLUE, False), (380, ORANGE, False), (600, ORANGE, True)):
        lines = [row for row in forecast if float(row["delay_ms"]) == delay_ms]
        x = [0, *(float(row["loss_pct"]) for row in lines)]
        middle, low, high = ([100, *(100 - float(row[f"lost{part}_pct"]) for row in lines)] for part in ("", "_high", "_low"))
        right.fill_between(x, low, high, color=color, alpha=0.13, linewidth=0, zorder=2)
        right.plot(x, middle, color=color, linestyle=(0, (4, 2)) if dashed else "-", zorder=3)
        rows = [row | {"mean_pct": 100 - row["mean_pct"]} for row in points(data, "e22", "LOST") if row["delay_ms"] == delay_ms]
        measured(right, [row["loss_pct"] for row in rows], rows, color, bars=(data, "e22", "accepted"), hollow=dashed)
        right.annotate(f"d = {delay_ms} ms", (10, middle[-1]), xytext=(8, 0), textcoords="offset points", va="center", annotation_clip=False)
    right.set_title("b) Pont sur la passerelle (E22)")
    for ax in (left, right):
        ax.set_xlim(0, 10)
        percent_axis(ax)
        ax.set_ylim(40, 100)
        ax.set_yticks(range(40, 101, 10), [f"{value}\u00a0%" for value in range(40, 101, 10)])
        ax.set_xticks((0, 1, 5, 10), ["0", "1", "5", "10"])
        ax.set_xlabel("pertes de la liaison dans chaque sens, en %")
    left.set_ylabel("réponses acceptées")
    add_key(left, loc="lower left", bbox_to_anchor=(0.03, 0.05), ncols=1)
    return figure


def load(data: pathlib.Path):
    """E3 and E8: the part of the answers that the radio transmits."""
    settings = {(0, 12): ("RX2 à SF12 (défaut)", ORANGE), (1, 12): ("sans RX2", BLUE), (0, 9): ("RX2 à SF9", GREEN)}
    lines = collections.defaultdict(list)
    for row in read(data / "prediction-load-curves.csv"):
        key = (int(row["delay_ms"]), int(row["rx_window"]), int(row["rx2_sf"]))
        lines[key].append((int(row["devices"]), float(row["transmitted_pct"])))
    rows = [row | {"name": name} for name in ("e3", "e8") for row in points(data, name, "transmitted")]
    figure, axes = plt.subplots(1, 2, figsize=(WIDTH, 2.55), sharey=True, layout="constrained")
    for ax, delay_ms, title in zip(axes, (100, 380), ("a) d = 100 ms", "b) d = 380 ms"), strict=True):
        for (window, factor), (label, color) in settings.items():
            line = lines.get((delay_ms, window, factor))
            if not line:
                continue
            x, y = zip(*line, strict=True)
            ax.plot(x, y, color=color, zorder=3)
            found = [row for row in rows if (row["delay_ms"], row["rx_window"], row["rx2_sf"]) == (delay_ms, window, factor)]
            for name in ("e3", "e8"):
                part = [{key: value for key, value in row.items() if key != "name"} for row in found if row["name"] == name]
                if part:
                    measured(ax, [row["devices"] for row in part], part, color, bars=(data, name, "transmitted"))
            ax.annotate(label, (x[-1], y[-1]), xytext=(7, 0), textcoords="offset points", va="center", annotation_clip=False)
        ax.set_title(title)
        ax.set_xlim(0, 50)
        ax.set_xticks((1, 10, 20, 30, 40, 50))
        ax.set_xlabel("nombre de capteurs (un message par 20 s)")
        percent_axis(ax, "réponses émises par la radio" if delay_ms == 100 else "")
    add_key(axes[0], loc="lower left", bbox_to_anchor=(0.03, 0.05))
    return figure


def settings(data: pathlib.Path):
    """E21, E9, E10, E13, E7 and E4: the measured limit for each setting. E21 is E1 on the computer of the others, except E4."""
    default = next((name for name in ("e21", "e20") if (data / name / "limits.csv").exists()), "e1")
    rows = [
        (default, "Réglage par défaut"), ("e9", "Délai RX1 de 5 s,\ndans le capteur seulement"), ("e10", "Déduplication de 50 ms"),
        ("e13", "Pont sur la passerelle"), ("e7", "RX2 seulement"), ("e4", "Délai RX1 de 5 s, dans\nla région et le capteur"),
    ]  # fmt: skip
    rows = [row for row in rows if row[0] != "e13" or (data / "e13" / "limits.csv").exists()]  # E13 comes last
    figure, ax = plt.subplots(figsize=(WIDTH, 0.42 * len(rows) + 0.45), layout="constrained")
    behind = {"facecolor": WHITE, "edgecolor": "none", "pad": 0.8}  # the grid does not cross a text
    for place, (name, _) in enumerate(rows):
        found = {row["window"]: float(row["limit_ms"] or row["predicted_ms"]) for row in read(data / name / "limits.csv")}
        rx1, total = found.get("RX1", 0), found["in_time"]
        text = f"{french(total)}\u00a0ms"
        ax.barh(place, rx1, height=0.42, color=BLUE, zorder=3)
        if total - rx1 > 1:  # RX2 helps. A small space separates the two parts.
            left = rx1 + 8 if rx1 else 0
            ax.barh(place, total - left, left=left, height=0.42, color=ORANGE, zorder=3)
            text += f" (RX1 : {french(rx1)}\u00a0ms)" if rx1 else ""
        ax.text(total + 22, place, text, va="center", color=TEXT, fontsize=8, bbox=behind)
    ax.axvline(SATELLITE_MS, color=TEXT, lw=0.9, ls=(0, (3, 3)), zorder=4)
    ax.text(SATELLITE_MS + 16, -0.62, "liaison par satellite (Stiri et al., 2026)", color=SECOND, fontsize=7.5, va="center", bbox=behind)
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


def causes(data: pathlib.Path):
    """E1: the lead time of each order when it arrives, and the answer of the gateway. One late order has two codes."""
    rows = read(data / "e1" / "causes.csv")
    limit = {row["window"]: row for row in read(data / "prediction-limits.csv") if row["experiment"] == "e1"}
    # The published limits contain m, k, e, p and p2: the line of the prediction goes through each limit with the slope of its window.
    lines = {"rx1": (float(limit["RX1"]["predicted_ms"]), 2, 0), "rx2": (float(limit["in_time"]["predicted_ms"]), 4, 280)}
    figure, ax = plt.subplots(figsize=(WIDTH, 2.75), layout="constrained")
    ax.axhspan(0, M_MS, color=TEXT, alpha=0.20, lw=0)
    ax.axhspan(-400, 0, color=TEXT, alpha=0.07, lw=0)
    names = {"rx1": ("ordres pour RX1", BLUE), "rx2": ("ordres pour RX2", ORANGE)}
    for window, (centre, slope, start) in lines.items():
        x = [start, 500]
        ax.plot(x, [M_MS + slope * (centre - value) for value in x], color=names[window][1], zorder=3)
        for row in rows:
            place = float(row["delay_ms"])
            answers = {key[4:]: int(value) for key, value in row.items() if key.startswith(window + "_") and "margin" not in key}
            if place > 500 or sum(answers.values()) < 25 or (place % 50 and round(place) % 10):
                continue
            low, middle, high = (float(row[f"{window}_margin_{part}_ms"]) + M_MS for part in (5, 50, 95))
            accepted = answers["NONE"] > sum(answers.values()) / 2
            ax.plot([place, place], [low, high], color=names[window][1], lw=0.9, zorder=4)
            ax.plot(place, middle, "o", ms=4.8, mfc=names[window][1] if accepted else WHITE, mec=names[window][1], mew=1.2, zorder=5)
    ax.text(105, M_MS + 2 * (lines["rx1"][0] - 105) + 45, "ordres pour RX1", color=TEXT, ha="left", va="bottom")
    ax.text(352, M_MS + 4 * (lines["rx2"][0] - 352) + 25, "ordres pour RX2,\naprès un refus", color=TEXT, ha="left", va="bottom")
    ax.text(6, M_MS / 2, "TOO_LATE", va="center", fontweight="bold", fontsize=7.5)
    ax.text(6, -30, "TOO_EARLY : l'instant d'émission est déjà passé", va="top", fontweight="bold", fontsize=7.5)
    ax.plot([], [], "o", ms=4.8, mfc=SECOND, mec=SECOND, label="ordres acceptés (plus de la moitié)")
    ax.plot([], [], "o", ms=4.8, mfc=WHITE, mec=SECOND, mew=1.2, label="ordres refusés")
    ax.plot([], [], color=SECOND, label="équation, avec les valeurs publiées")
    ax.legend(frameon=False, loc="upper right", fontsize=7.5, handlelength=1.5)
    ax.set_xlim(0, 500)
    ax.set_ylim(-400, 700)
    ax.set_xticks(range(0, 501, 50))
    ax.set_yticks(range(-400, 601, 200), ["\u2212400", "\u2212200", "0", "200", "400", "600"])
    ax.grid(axis="y")
    ax.set_xlabel("délai de la liaison dans un sens, en ms")
    ax.set_ylabel("avance de l'ordre à son arrivée, en ms")
    return figure


def gateways(data: pathlib.Path):
    """E11: the plane of the two delays. The slow gateway has the better signal. Zones: published model. Points: measurement."""
    # The limits of E9 are those of E1, and each set of predictions has them.
    first, second = (float(row["predicted_ms"]) for row in read(prediction(data, "e11") / "prediction-limits.csv") if row["experiment"] == "e9")
    one, three = 2 * first, 4 * second  # RX1: d1 + d2 < one. RX2: d1 + 3 d2 < three
    figure, ax = plt.subplots(figsize=(WIDTH, 3.4), layout="constrained")
    x = [value / 2 for value in range(0, 901)]
    diagonal, late = x, [value + 200 for value in x]
    clip = lambda values, top: [min(max(value, low), high) for value, low, high in zip(values, diagonal, top, strict=True)]  # noqa: E731
    rx1, rx2 = clip([one - value for value in x], late), clip([(three - value) / 3 for value in x], late)
    rx2 = [max(a, b) for a, b in zip(rx1, rx2, strict=True)]
    ax.fill_between(x, diagonal, rx1, color=BLUE, alpha=0.22, lw=0)
    ax.fill_between(x, rx1, rx2, color=ORANGE, alpha=0.25, lw=0)
    ax.fill_between(x, rx2, late, color=TEXT, alpha=0.38, lw=0)
    # Above the diagonal + 200 ms, the server does not see the slow copy: only the fast gateway counts.
    for low, high, color, alpha in ((0, first, BLUE, 0.22), (first, second, ORANGE, 0.25), (second, 450, TEXT, 0.38)):
        part = [value for value in x if low <= value <= high]
        ax.fill_between(part, [value + 200 for value in part], 650, color=color, alpha=alpha, lw=0)
    ax.plot(x, late, color=TEXT, lw=1.1, ls=(0, (6, 4)))
    ax.plot(x, diagonal, color=SECOND, lw=0.8)
    colors = {"RX1": BLUE, "RX2": ORANGE, "LOST": "#3a3a3a"}
    found = collections.defaultdict(dict)
    for row in read(data / "e11" / "points.csv"):
        if row["choice"] == "slow":
            found[float(row["delay_ms"]), float(row["second_delay_ms"])][row["quantity"]] = float(row["mean_pct"])
    behind = {"facecolor": WHITE, "edgecolor": "none", "alpha": 0.8, "pad": 1.2}  # the text is on several colors
    for (fast, slow), shares in sorted(found.items()):
        best = max(shares, key=shares.get)
        ax.plot(fast, slow, "o", ms=7.5, mfc=colors[best], mec=WHITE, mew=1.2, zorder=5, clip_on=False)
        if shares[best] < 99.5:  # else the color says all: each answer has this result
            ax.text(fast + 9, slow, f"{french(shares[best])}\u00a0%", va="center", fontsize=7.5, bbox=behind, zorder=6)
    ax.text(112, 350, "écart de 200 ms", fontsize=7.5, ha="right", va="center")
    ax.text(140, 560, "copie lente ignorée :\nla passerelle rapide répond", ha="center", va="center")
    ax.text(190, 238, "la passerelle lente répond", ha="center", va="center", rotation=24, rotation_mode="anchor")
    ax.text(380, 200, "impossible : la passerelle lente\nserait la plus rapide", ha="center", va="center", color=SECOND, fontsize=7.5)
    ax.set_xlim(0, 450)
    ax.set_ylim(0, 650)
    ax.set_xlabel("délai de la passerelle rapide, en ms")
    ax.set_ylabel("délai de la passerelle lente, en ms")
    for color, alpha, label in ((BLUE, 0.22, "réponse en RX1"), (ORANGE, 0.25, "réponse en RX2"), (TEXT, 0.38, "réponse perdue")):
        ax.fill_between([], [], [], color=color, alpha=alpha, lw=0, label=label)
    ax.plot([], [], "o", ms=7.5, mfc=SECOND, mec=WHITE, mew=1.2, label="mesure, avec la même couleur")
    ax.legend(frameon=False, loc="lower right", fontsize=7.5, handlelength=1.2, handleheight=0.9)
    return figure


def servers(data: pathlib.Path):
    """The same slow link with two servers (E1 above E17). With the data of E19: the second server, official and without the
    division of the round trip by two. Dark: lost, although RX2 was possible. This figure must also be clear without the report."""
    titles = {
        "e1": "ChirpStack 4.20.1 : RX1, puis RX2 après un refus",
        "e17": "The Things Stack 3.37.0 : la fenêtre est choisie avec la moitié de l'aller-retour",
        "e19": "La même version, modifiée : la fenêtre est choisie avec l'aller-retour entier",
    }
    names = ("e17", "e19") if (data / "e19/points.csv").exists() else ("e1", "e17")
    figure, axes = plt.subplots(2, 1, figsize=(WIDTH, 3.4), sharex=True, layout="constrained")
    for ax, name, letter in zip(axes, names, "ab", strict=True):
        x, rx1 = curve(data, name, "rx1_pct")
        total = [a + b for a, b in zip(rx1, curve(data, name, "rx2_pct")[1], strict=True)]
        ax.fill_between(x, 0, rx1, color=BLUE, alpha=0.16, lw=0)
        ax.fill_between(x, rx1, total, color=ORANGE, alpha=0.16, lw=0)
        if name != "e1":
            avoidable = curve(data, name, "lost_rx2_possible_pct")[1]
            ax.fill_between(x, total, [a + b for a, b in zip(total, avoidable, strict=True)], color=TEXT, alpha=0.3, lw=0)
            ax.axvline(SATELLITE_MS, color=SECOND, lw=0.9, ls=(0, (3, 3)), zorder=2)
        for quantities, line, color in ((("RX1", "RX2"), total, ORANGE), (("RX1",), rx1, BLUE)):
            ax.plot(x, line, color=color, zorder=3)
            tables = [points(data, name, quantity) for quantity in quantities]
            rows = [{"delay_ms": same[0]["delay_ms"], "mean_pct": sum(row["mean_pct"] for row in same)} for same in zip(*tables, strict=True)]
            rows = [row for row in rows if name != "e1" or row["delay_ms"] % 50 == 0]
            measured(ax, [row["delay_ms"] for row in rows], rows, color)
        if name == "e19":
            for place, text in ((105, "acceptés en RX1"), (500, "acceptés en RX2"), (885, "sans ordre\n(prédiction)")):
                ax.text(place, 50, text, ha="center", va="center")
        else:
            limits = [float(row["limit_ms"]) for row in read(data / name / "limits.csv")]  # from the shortest delay to the longest
            for value in limits:
                ax.annotate(f"{french(value)}\u00a0ms", (value, 50), xytext=(6, 0), textcoords="offset points", va="center",
                            fontweight="bold", bbox={"fc": WHITE, "ec": "none", "pad": 1, "alpha": 0.8}, zorder=6)  # fmt: skip
            ax.text(limits[0] * 0.42, 50, "acceptés en RX1", ha="center", va="center")
            ax.text((limits[-1] + 1000) / 2 + 25, 25, "perdus", ha="center", va="center")
        if name == "e17":
            ax.text(660, 25, "acceptés\nen RX2", ha="center", va="center")
            ax.text(387, 78, "perdus : RX2\nreste possible", ha="center", va="center", bbox={"fc": WHITE, "ec": "none", "pad": 1.5, "alpha": 0.8}, zorder=6)
            ax.text(SATELLITE_MS + 7, 22, "liaison par\nsatellite\n(343 ms)", va="center", fontsize=7.5, linespacing=1.1)
        elif name == "e1":
            ax.text(sum(limits) / 2 + 14, 80, "RX2", ha="center", va="center")
        ax.set_title(f"{letter}) {titles[name]}")
        percent_axis(ax, "messages (cumul)")
        ax.set_xlim(0, 1000)
    if names[0] == "e17":  # the free place is narrow
        add_key(axes[0], line="prédiction faite\navant la mesure", loc="center right", bbox_to_anchor=(1, 0.78), ncols=1)
    else:
        add_key(axes[0], loc="center right", bbox_to_anchor=(1, 0.62))
    axes[1].set_xticks(range(0, 1001, 100), [french(value) for value in range(0, 1001, 100)])
    axes[1].set_xlabel("délai de la liaison dans un sens, en ms (en gras : la moitié des messages y change de résultat)")
    return figure


def rhythm(data: pathlib.Path):
    """The two speeds of the computer. Left: the time p of the server for each uplink. Right: p and k in E1, for each moment of the
    period in which the fast answers come back (rhythm.py)."""
    figure, axes = plt.subplots(2, 2, figsize=(WIDTH, 3.2), sharex="col", layout="constrained", gridspec_kw={"width_ratios": (1, 1.15)})
    for ax, name, title in ((axes[0, 0], "e1", "a) E1, le 25 décembre"), (axes[1, 0], "e4", "b) E4, depuis le 26 décembre")):
        runs = [row["run"] for row in read(data / name / "runs.csv")]
        values = [p / 1000 for run in runs for _, p, _ in uplinks_of(data / name / "runs", run)]
        counts, starts, _ = ax.hist(values, bins=range(300, 382, 2), color=SECOND, alpha=0.75, weights=[100 / len(values)] * len(values))
        for edge, patch in zip(starts, ax.patches, strict=False):
            if edge < FAST_US / 1000:
                patch.set(color=GREEN, alpha=1)
        ax.set_title(title)
        ax.set_ylim(0, 1.12 * max(counts))
        ax.set_yticks(range(0, round(1.12 * max(counts)), 5 if max(counts) < 25 else 20))
        ax.set_ylabel("réponses, en %")
        fast = 100 * sum(value < FAST_US / 1000 for value in values) / len(values)
        ax.text(321, 0.93 * ax.get_ylim()[1], f"rapides\u00a0: {french(fast)}\u00a0%", va="top", fontsize=7.5, color=GREEN, fontweight="bold")
        if name == "e1":
            ax.text(358, 0.62 * ax.get_ylim()[1], f"lentes\u00a0: {french(100 - fast)}\u00a0%", va="top", fontsize=7.5, color=SECOND, fontweight="bold")
    axes[1, 0].set_xlabel("temps de réponse p du serveur, en ms")
    axes[1, 0].set_xlim(300, 381)
    lines = read(data / "e1" / "rhythm.csv")
    x = [float(row["moment_s"]) for row in lines]
    top, bottom = axes[:, 1]
    top.fill_between(x, [float(row["p_10_ms"]) for row in lines], [float(row["p_90_ms"]) for row in lines], color=SECOND, alpha=0.18, lw=0)
    for ax, key, title, ticks in ((top, "p_50_ms", "c) E1 : p en ms (zone grise : de 10 à 90 %)", (315, 330, 345)), (bottom, "k_50_ms", "d) E1 : k en ms", (0, 0.4, 0.8))):
        ax.plot(x, [float(row[key]) for row in lines], color=TEXT, zorder=3)
        ax.plot(x, [float(row[key]) for row in lines], "o", ms=3.4, mfc=TEXT, mec=WHITE, mew=0.6, zorder=4)
        ax.set_yticks(ticks, [french(tick, 0 if tick > 1 or tick == 0 else 1) for tick in ticks])
        ax.grid(axis="y")
        ax.set_title(title)
    bottom.set_ylim(0, 1)
    bottom.set_xlabel("moment dans la période de 12,5 s, en s")
    return figure


def rule(data: pathlib.Path):
    """Each order of E17 and E19 near the limit between the two windows: the round trip A, and the time that is left before RX1 when the
    order leaves the server. The orders of E17 give the rule (tts/rule.py). Those of E19 do not give its factor: they only agree with the
    complete round trip, so this line is dashed."""
    found = {row["experiment"]: row for row in read(data / "rule.csv")}
    figure, axes = plt.subplots(1, 2, figsize=(WIDTH, 2.7), sharey=True, layout="constrained", gridspec_kw={"width_ratios": (1.55, 1)})
    panels = (("e17", "a) E17, le serveur officiel\u00a0: A\u00a0/\u00a02 + {}\u00a0ms", (875, 1225)), ("e19", "b) E19\u00a0: A + {}\u00a0ms", (370, 630)))
    for ax, (name, title, ends) in zip(axes, panels, strict=True):
        factor, constant = float(found[name]["factor"]), float(found[name]["constant_ms"])
        orders = [order for run in read(data / name / "runs.csv") for order in orders_of(run, read(data / name / "runs" / f"{run['run']}.tool.csv"))]
        for rx1, color, label in ((True, BLUE, "ordre pour RX1"), (False, ORANGE, "ordre pour RX2")):
            near = [order for order in orders if order.rx1 == rx1 and not order.first and ends[0] < order.round_trip_us / 1000 < ends[1]]
            ax.plot([order.round_trip_us / 1000 for order in near], [order.left_us / 1000 for order in near], "o", ms=2.6, mfc=color, mec="none",
                    label=label, zorder=4)  # fmt: skip
        style, label = ("-", "a) règle donnée par ces ordres") if name == "e17" else ((0, (5, 2)), "b) règle attendue")
        ax.plot(ends, [factor * end + constant for end in ends], color=TEXT, lw=1.1, ls=style, label=label, zorder=5)
        ax.set_title(title.format(french(constant, 1)))
        ax.set_xlim(*ends)
        ax.set_ylim(485, 603)
        ax.grid(axis="y")
        ax.set_xlabel("aller-retour A de la liaison, en ms")
    axes[0].set_xticks(range(900, 1201, 50), [french(value) for value in range(900, 1201, 50)])
    axes[0].set_ylabel("temps restant avant RX1, en ms")
    marks = dict(pair for ax in axes for pair in zip(*reversed(ax.get_legend_handles_labels()), strict=True))
    figure.legend(marks.values(), marks.keys(), loc="outside lower center", ncols=4, frameon=False, fontsize=7.5, handlelength=1.9, columnspacing=1.3)
    return figure

FIGURES = {"delay": delay, "limits": limits, "causes": causes, "loss": loss, "load": load, "settings": settings, "gateways": gateways, "servers": servers, "rhythm": rhythm, "rule": rule}


def main() -> int:
    parser = argparse.ArgumentParser(description="Figures of the report")
    parser.add_argument("names", nargs="*", metavar="NAME", help=f"{', '.join(FIGURES)} (default: all)")
    parser.add_argument("--data", type=pathlib.Path, default=pathlib.Path("data"))
    parser.add_argument("--output", type=pathlib.Path, default=pathlib.Path("figures"))
    parser.add_argument("--png", action="store_true", help="write a PNG file too")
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
        # Without a date and without compression, equal data give equal files on each computer. A PNG file is always compressed.
        figure.savefig(args.output / f"{name}.pdf", metadata={"CreationDate": None, "Producer": None, "Creator": None})
        figure.savefig(args.output / f"{name}.svg", metadata={"Date": None, "Creator": None})
        if args.png:
            figure.savefig(args.output / f"{name}.png", dpi=300, metadata={"Software": None})
        plt.close(figure)
        print(args.output / f"{name}.pdf")
    for text in missing:
        print(f"not made: {text}", file=sys.stderr)
    return 1 if args.names and missing else 0


if __name__ == "__main__":
    sys.exit(main())
