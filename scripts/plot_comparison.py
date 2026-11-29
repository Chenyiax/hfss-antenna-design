"""Create shareable static comparison figures from real HFSS CSV exports.

Optional dependency: matplotlib (the core build pipeline is standard-library only).
"""
import argparse
import json
import math
from pathlib import Path

from results import frequency_column, numeric_rows, read_csv, s11_to_vswr


def trace(folder, filename, expression):
    rows = read_csv(Path(folder) / filename)
    indices = [i for i, h in enumerate(rows[0]) if expression in h]
    if len(indices) != 1:
        raise ValueError("Expected one %s trace in %s" % (expression, filename))
    fi, scale = frequency_column(rows)
    return sorted((x * scale, y) for x, y in numeric_rows(rows, fi, indices, strict=True))


def make_plots(baseline, final, output):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    baseline, final, output = Path(baseline), Path(final), Path(output)
    spec = json.loads((final / "design_spec.json").read_text(encoding="utf-8"))
    limit_db = spec.get("targets", {}).get("vswr_db_max")
    limit_linear = 10 ** (limit_db / 20) if limit_db is not None else spec["targets"].get("vswr_max", 2)
    limit_s11 = 20 * math.log10((limit_linear - 1) / (limit_linear + 1))
    output.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 10,
                         "axes.spines.top": False, "axes.spines.right": False,
                         "axes.grid": True, "grid.alpha": .25, "figure.dpi": 130})
    fig, axes = plt.subplots(2, 2, figsize=(12, 8), constrained_layout=True)
    all_s11_db = []
    all_vswr_db, all_impedance, all_loss = [], [], []
    for folder, role, color in [(baseline, "Reference", "#777777"),
                                (final, "Final", "#006eaf")]:
        run_spec = json.loads((folder / "design_spec.json").read_text(encoding="utf-8-sig"))
        label = role + " (" + run_spec.get("metal", {}).get("model", "pec") + ")"
        if run_spec["simulation"].get("screening_only"):
            label += ", 3 discrete points"
        data = trace(folder, "s11.csv", "dB(S(Port1,Port1))")
        xs, ys = zip(*data)
        all_s11_db.extend(ys)
        axes[0, 1].plot(xs, ys, label=label, color=color, lw=2)
        vswr_db = [20 * math.log10(s11_to_vswr(v)) if v < 0 else float("nan") for v in ys]
        all_vswr_db.extend(value for value in vswr_db if math.isfinite(value))
        axes[0, 0].plot(xs, vswr_db, label=label, color=color, lw=2)
        if (folder / "impedance.csv").exists():
            for expression, style in [("re(Z(Port1,Port1))", "-"), ("im(Z(Port1,Port1))", "--")]:
                values = trace(folder, "impedance.csv", expression)
                x, y = zip(*values)
                all_impedance.extend(y)
                axes[1, 0].plot(x, y, style, label=label + (" R" if style == "-" else " X"), color=color, lw=1.8)
        loss = [-10 * math.log10(1 - 10 ** (v / 10)) if v < 0 else float("nan") for v in ys]
        all_loss.extend(value for value in loss if math.isfinite(value))
        axes[1, 1].plot(xs, loss, label=label, color=color, lw=2)
    axes[0, 1].axhline(limit_s11, color="#b34039", ls=":", label="Requested limit: %.2f dB" % limit_s11)
    axes[0, 1].axhline(-10, color="#98844d", ls=":", label="-10 dB bandwidth")
    axes[0, 0].axhline(20 * math.log10(limit_linear), color="#b34039", ls=":",
                       label="Requested limit: %.3g dB" % (20 * math.log10(limit_linear)))
    axes[1, 0].axhline(50, color="#98844d", ls=":", label="R = 50 ohm")
    axes[1, 0].axhline(0, color="#98844d", ls=":")
    impedance_limits = (min(-60, 20 * math.floor(min(all_impedance or [0]) / 20)),
                        max(160, 20 * math.ceil(max(all_impedance or [50]) / 20)))
    settings = [(axes[0, 0], "User's requested VSWR scale", "dB(VSWR) = 20 log10(VSWR)",
                 (0, max(10, 2 * math.ceil(max(all_vswr_db or [0]) / 2)))),
                (axes[0, 1], "Reflection coefficient", "S11 (dB)",
                 (min(-40, 10 * math.floor(min(all_s11_db) / 10)), 0)),
                (axes[1, 0], "Port input impedance", "Impedance (ohm)", impedance_limits),
                (axes[1, 1], "Mismatch loss only", "Mismatch loss (dB)",
                 (0, max(2, math.ceil(max(all_loss or [0])))))]
    for ax, title, ylabel, ylim in settings:
        ax.axvline(spec["frequency_ghz"], color="black", ls="--", lw=.8)
        if "match_band_ghz" in spec["targets"]:
            ax.axvspan(*spec["targets"]["match_band_ghz"], color="#20834a", alpha=.06)
        ax.set(xlim=tuple(spec["band_ghz"]), ylim=ylim, xlabel="Frequency (GHz)", ylabel=ylabel, title=title)
        ax.legend(fontsize=8, loc="best")
    fig.suptitle("%.4g GHz antenna: solved HFSS results\nReference and final run; see design report for physical and numerical settings" %
                 spec["frequency_ghz"],
                 fontsize=14)
    fig.savefig(output / "matching_comparison.png")
    fig.savefig(output / "matching_comparison.svg")
    plt.close(fig)

    fig, ax = plt.subplots(figsize=(9, 8), subplot_kw={"projection": "polar"}, constrained_layout=True)
    for filename, label, color in [("E_Plane_Phi90.csv", "E plane: phi=90 deg (YZ)", "#006eaf"),
                                   ("H_Plane_Phi0.csv", "H plane: phi=0 deg (XZ)", "#d96b2a")]:
        rows = read_csv(final / filename)
        ti = next(i for i, h in enumerate(rows[0]) if "Theta" in h)
        gi = next(i for i, h in enumerate(rows[0]) if "dB(RealizedGainTotal)" in h)
        values = sorted((t % 360, g) for t, g in numeric_rows(rows, ti, [gi], strict=True))
        if values:
            values.append((values[0][0] + 360, values[0][1]))
        ax.plot([math.radians(t) for t, g in values], [max(g, -40) + 40 for t, g in values],
                label=label, color=color, lw=2)
    ax.set_theta_zero_location("N")
    ax.set_theta_direction(-1)
    ticks = list(range(0, 360, 30))
    ax.set_thetagrids(ticks, labels=[str(t if t <= 180 else t - 360) + " deg" for t in ticks])
    ax.set_xlim(0, 2 * math.pi)
    gain_rows = read_csv(final / "realized_gain.csv")
    gain_col = next(i for i, h in enumerate(gain_rows[0]) if "dB(RealizedGainTotal)" in h)
    peak_gain = max(float(row[gain_col]) for row in gain_rows[1:] if row)
    upper_gain = max(5, math.ceil(peak_gain))
    ax.set_ylim(0, 40 + upper_gain)
    ax.set_yticks([0, 10, 20, 30, 40, 40 + upper_gain])
    ax.set_yticklabels(["-40", "-30", "-20", "-10", "0", "%g dBi" % upper_gain])
    ax.set_rlabel_position(67.5)
    ax.set_title("Total realized gain at %.4g GHz\nAbsolute gain; no normalization; 1 deg theta steps" %
                 spec["frequency_ghz"], pad=25)
    ax.legend(loc="center left", bbox_to_anchor=(1.12, .5), fontsize=9)
    fig.savefig(output / "radiation_cuts.png")
    fig.savefig(output / "radiation_cuts.svg")
    plt.close(fig)

    # A complete 3D view from the same 1-degree full-sphere CSV used for metrics.
    import numpy as np
    from mpl_toolkits.mplot3d import Axes3D  # Registers the projection on AEDT's older Matplotlib.
    rows = read_csv(final / "realized_gain.csv")
    ti = next(i for i, h in enumerate(rows[0]) if h.strip().lower() == "theta [deg]")
    pi = next(i for i, h in enumerate(rows[0]) if h.strip().lower() == "phi [deg]")
    gi = next(i for i, h in enumerate(rows[0]) if "dB(RealizedGainTotal)" in h)
    angular = [(float(row[ti]), float(row[pi]), float(row[gi])) for row in rows[1:] if row]
    theta = sorted({t for t, p, g in angular})
    phi = sorted({p for t, p, g in angular})
    lookup = {(t, p): g for t, p, g in angular}
    gain = np.array([[lookup[(t, p)] for p in phi] for t in theta])
    th, ph = np.meshgrid(np.radians(theta), np.radians(phi), indexing="ij")
    radius = 10 ** (gain / 10)
    x, y, z = radius * np.sin(th) * np.cos(ph), radius * np.sin(th) * np.sin(ph), radius * np.cos(th)
    norm = matplotlib.colors.Normalize(vmin=-20, vmax=max(5, float(np.max(gain))))
    fig = plt.figure(figsize=(9, 7), constrained_layout=True)
    ax = fig.add_subplot(111, projection="3d")
    ax.plot_surface(x, y, z, facecolors=plt.cm.viridis(norm(gain)), linewidth=0,
                    rcount=len(theta), ccount=len(phi), shade=False, antialiased=True)
    extent = float(np.max(radius))
    ax.set(xlim=(-extent, extent), ylim=(-extent, extent), zlim=(-extent, extent),
           xlabel="X", ylabel="Y", zlabel="Z")
    if hasattr(ax, "set_box_aspect"):
        ax.set_box_aspect((1, 1, 1))
    ax.view_init(elev=20, azim=-55)
    mappable = plt.cm.ScalarMappable(norm=norm, cmap="viridis")
    mappable.set_array(gain)
    fig.colorbar(mappable, ax=ax, shrink=.65, label="Total realized gain (dBi)")
    ax.set_title("Full-sphere total realized gain at %.3g GHz\nRadius: linear power gain; source grid: 1 degree" %
                 spec["frequency_ghz"])
    fig.savefig(output / "radiation_3d.png")
    plt.close(fig)
    print(output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline")
    parser.add_argument("final")
    parser.add_argument("output")
    args = parser.parse_args()
    make_plots(args.baseline, args.final, args.output)
