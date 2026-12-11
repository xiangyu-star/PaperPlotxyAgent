"""Source-data reconstruction baseline renderer (semantic-complete).

Deterministic baseline from publisher source data, driven solely by
source_data_reconstruction_plan. The renderer is plan-complete:

- plot_type: scatter | boxplot | dotplot | bar
- continuous colour mapping (colour_column -> colormap + colorbar)
- categorical colour mapping with plan palette (no default guessing when the
  plan supplies a palette; deterministic categorical fallback otherwise)
- linear regression line + correlation (Pearson r) + two-sided t-test P
- significance bracket annotation (geom_signif style) from plan.significance
- coord_flip (horizontal boxes) from plan.coord_flip
- axis labels (from plan; falls back to column names only when plan is empty)
- legend (title/position/order from plan)
- panel label text (from plan; NO debug title ever rendered)
- title only rendered when the plan explicitly provides a title

No hardcoding of any paper/figure/trait. No aesthetic guessing beyond what the
plan/caption semantics support. Visual style refinements remain G2/G3 concerns.
"""

import datetime
import json
import os


def _now():
    return datetime.datetime.now().astimezone().strftime("%Y-%m-%dT%H:%M:%S%z")


try:
    import matplotlib.pyplot as plt
    _HAS_MPL = True
except Exception:
    _HAS_MPL = False


def _read_table_rows(path, sheet_name=None):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".xlsx":
        try:
            from openpyxl import load_workbook
            wb = load_workbook(path, read_only=True, data_only=True)
            ws = wb[sheet_name] if sheet_name and sheet_name in wb.sheetnames else wb.worksheets[0]
            rows = [list(r) for r in ws.iter_rows(values_only=True)]
            wb.close()
            return rows
        except ImportError:
            return None
    import csv
    delim = "\t" if ext in (".tsv", ".txt") else ","
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
        sample = f.read(4096)
    if ext in (".csv",):
        delim = "," if sample.count(",") >= sample.count("\t") else "\t"
    with open(path, "r", encoding="utf-8", errors="replace", newline="") as f:
        return list(csv.reader(f, delimiter=delim))


def _index(header, col):
    if col is None:
        return None
    cl = str(col).strip().lower()
    for i, h in enumerate(header):
        if str(h).strip().lower() == cl:
            return i
    for i, h in enumerate(header):
        if cl and (cl in str(h).lower() or str(h).lower() in cl):
            return i
    return None


def _find_header_row(rows, x_col, y_col):
    """Find the row index whose cells contain the x/y column names.

    Some publisher sheets carry a title row before the header. We scan the first
    few rows for one containing both x and y column names (partial match ok).
    """
    xl = str(x_col or "").strip().lower()
    yl = str(y_col or "").strip().lower()
    for i, row in enumerate(rows[:6]):
        cells = [str(c) if c is not None else "" for c in row]
        joined = " ".join(cells).lower()
        has_x = xl and (xl in joined)
        has_y = yl and (yl in joined)
        if has_x and has_y:
            return i
    return None


def _is_number(v):
    try:
        float(v)
        return True
    except (TypeError, ValueError):
        return False


def _num(v):
    try:
        f = float(v)
        return f
    except (TypeError, ValueError):
        return None


def _categorical_palette(categories):
    """Deterministic colour palette for categorical classes."""
    base = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd", "#ff7f0e",
            "#8c564b", "#e377c2", "#7f7f7f", "#bcbd22", "#17becf"]
    return [base[i % len(base)] for i in range(len(categories))]


def _plan_palette_for(plan, categories):
    """Resolve a palette: plan.palette overrides, else deterministic fallback."""
    plan_palette = (plan.get("palette") or {})
    mapped = {}
    for cat in categories:
        key = str(cat)
        if key in plan_palette:
            mapped[key] = plan_palette[key]
    if len(mapped) == len(categories):
        return mapped
    fallback = _categorical_palette(categories)
    return {key: mapped.get(key, fallback[i]) for i, key in enumerate(categories)}


def _linear_regression(xs, ys):
    import numpy as np
    x = np.asarray(xs, dtype=float)
    y = np.asarray(ys, dtype=float)
    slope, intercept = np.polyfit(x, y, 1)
    y_pred = slope * x + intercept
    ss_res = float(np.sum((y - y_pred) ** 2))
    ss_tot = float(np.sum((y - np.mean(y)) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0 else 0.0
    return slope, intercept, r2


def _pearson_r(xs, ys):
    import numpy as np
    x = np.asarray(xs, dtype=float)
    y = np.asarray(ys, dtype=float)
    if len(x) < 3 or np.std(x) == 0 or np.std(y) == 0:
        return float("nan")
    return float(np.corrcoef(x, y)[0, 1])


def _two_sided_t_pvalue(xs, ys, slope, r):
    """P-value of the regression slope via t = r*sqrt(n-2)/sqrt(1-r^2)."""
    import math
    n = len(xs)
    if n <= 2 or r != r:
        return float("nan")
    if abs(r) >= 1.0:
        return 0.0
    from scipy import stats
    t = abs(r) * math.sqrt((n - 2) / (1 - r * r))
    return float(2 * (1 - stats.t.cdf(t, df=n - 2)))


def _two_sample_test(values_a, values_b, method="t.test"):
    """Two-sided unpaired t-test (Welch by default) or Wilcoxon rank-sum."""
    from scipy import stats
    a = [v for v in values_a if v == v]
    b = [v for v in values_b if v == v]
    if len(a) < 2 or len(b) < 2:
        return {"statistic": None, "p_value": None}
    if "wilcox" in method.lower() or "mann" in method.lower():
        st, p = stats.mannwhitneyu(a, b, alternative="two-sided")
        return {"statistic": float(st), "p_value": float(p), "method": "Mann-Whitney U"}
    st, p = stats.ttest_ind(a, b, equal_var=False)
    return {"statistic": float(st), "p_value": float(p), "method": "Welch two-sided t-test"}


def _p_label(p):
    if p is None:
        return ""
    if p <= 2.2e-16:
        return "P < 2.2e-16"
    if p < 0.001:
        return "P = %.1e" % p
    if p < 0.01:
        return "P = %.3f" % p
    if p < 0.05:
        return "P = %.3f" % p
    return "P = %.2f" % p


class SourceDataReconstructionBaseline:
    def __init__(self, source_data_path, plan, out_dir, baseline_name="baseline_rendered.png"):
        self.source_data_path = source_data_path
        self.plan = plan or {}
        self.out_dir = out_dir
        self.baseline_name = baseline_name

    # ------------------------------------------------------------------ render
    def render(self):
        import numpy as np
        os.makedirs(self.out_dir, exist_ok=True)
        sheet = self.plan.get("selected_source_table", "")
        rows = _read_table_rows(self.source_data_path, sheet_name=sheet)
        if not rows:
            return {"status": "failed", "reason": "source data table unreadable",
                    "evidence_needed": ["selected source table"]}

        plot_type = (self.plan.get("plot_type") or "scatter").lower()
        x_col = self.plan.get("x_column", "")
        y_col = self.plan.get("y_column", "")
        colour_col = self.plan.get("colour_column", "") or None
        group_col = self.plan.get("group_column", "") or None
        panel_id = self.plan.get("panel_id", "") or ""

        header_row_idx = _find_header_row(rows, x_col, y_col)
        if header_row_idx is None:
            return {"status": "failed",
                    "reason": "x/y columns not found in source table header: %s"
                              % [str(c) for c in rows[0]]}
        header = [str(c).strip() for c in rows[header_row_idx]]

        xi = _index(header, x_col)
        yi = _index(header, y_col)
        ci = _index(header, colour_col) if colour_col else None
        gi = _index(header, group_col) if group_col else None
        if xi is None or yi is None:
            return {"status": "failed",
                    "reason": "x/y columns not found in source table header: %s" % header}

        data = []
        colour_type = (self.plan.get("colour_type") or "").lower()
        for r in rows[header_row_idx + 1:]:
            if plot_type in ("boxplot", "dotplot", "bar"):
                xv = str(r[xi]).strip() if r[xi] is not None else ""
            else:
                xv = _num(r[xi])
            yv = _num(r[yi])
            if plot_type in ("scatter",):
                if xv is None or yv is None or (xv != xv) or (yv != yv):
                    continue
            elif not xv or yv is None or yv != yv:
                continue
            c = None
            if ci is not None:
                raw = r[ci]
                if colour_type == "categorical_direction" or not _is_number(raw):
                    c = str(raw) if raw is not None else None
                else:
                    fv = _num(raw)
                    c = fv if fv is not None else None
            g = str(r[gi]).strip() if gi is not None and r[gi] is not None else None
            data.append({"x": xv, "y": yv, "c": c, "g": g})

        if not data:
            return {"status": "failed", "reason": "no rows after missing-data rule"}

        ys = np.array([d["y"] for d in data], dtype=float)
        cs = [d["c"] for d in data]
        has_colour = any(c is not None for c in cs)
        categorical_colour = has_colour and any(isinstance(c, str) for c in cs if c is not None)

        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
        except ImportError:
            return {"status": "failed", "reason": "matplotlib unavailable"}

        fig, ax = plt.subplots(figsize=(6, 5), dpi=150)

        if plot_type in ("boxplot", "dotplot"):
            render = self._render_boxplot
        elif plot_type == "bar":
            render = self._render_bar
        else:
            render = self._render_scatter

        # significance brackets (geom_signif style) handled per plot type
        return render(ax, fig, data, x_col, y_col, colour_col,
                      has_colour, categorical_colour, cs)

    # ---------------------------------------------------------------- scatter
    def _render_scatter(self, ax, fig, data, x_col, y_col, colour_col, cs,
                        has_colour, categorical_colour, ys=None):
        import numpy as np
        xs = np.array([d["x"] for d in data], dtype=float)
        ys = np.array([d["y"] for d in data], dtype=float)
        slope, intercept, r2 = _linear_regression(xs, ys)
        r_pearson = _pearson_r(xs, ys)
        p_value = _two_sided_t_pvalue(xs, ys, slope, r_pearson)

        if has_colour and colour_col:
            if categorical_colour:
                cats = sorted({c for c in cs if c is not None})
                col_map = _plan_palette_for(self.plan, cats)
                colours = [col_map.get(c, "#888888") if c is not None else "#cccccc" for c in cs]
                ax.scatter(xs, ys, c=colours, s=8, alpha=0.7)
                self._add_legend(ax, col_map, colour_col)
            else:
                cvals = np.array([c if c is not None else np.nan for c in cs], dtype=float)
                sc = ax.scatter(xs, ys, c=cvals, cmap=self._cmap(), s=8, alpha=0.7)
                cb = fig.colorbar(sc, ax=ax)
                cb.set_label(str(colour_col))
        else:
            ax.scatter(xs, ys, s=8, alpha=0.6)

        if self.plan.get("regression_line", True):
            x_line = np.linspace(np.min(xs), np.max(xs), 200)
            y_line = slope * x_line + intercept
            ax.plot(x_line, y_line, color="black", lw=1.5)

        ann = []
        if r_pearson == r_pearson:
            ann.append("R = %.3f" % r_pearson)
        if p_value == p_value:
            ann.append(_p_label(p_value))
        if self.plan.get("annotation_position", "corner") == "corner":
            ax.text(0.03, 0.97, "\n".join(ann), transform=ax.transAxes, fontsize=9,
                    va="top", ha="left", bbox=dict(boxstyle="round,pad=0.3",
                                                   fc="white", alpha=0.8))
        self._set_axes(ax, x_col, y_col)
        return self._finish(ax, fig, data, colour_col)

    # ----------------------------------------------------------------- boxplot
    def _render_boxplot(self, ax, fig, data, x_col, y_col, colour_col,
                        has_colour, categorical_colour, cs=None):
        import numpy as np
        groups = {}
        for d in data:
            groups.setdefault(str(d["x"]), []).append(d["y"])
        order = (self.plan.get("group_order") or [])
        if order:
            labels = [str(o) for o in order if str(o) in groups]
            labels += [k for k in groups if k not in labels]
        else:
            labels = sorted(groups.keys())
        values = [groups[k] for k in labels]
        if not values:
            return {"status": "failed", "reason": "no boxplot groups"}

        coord_flip = bool(self.plan.get("coord_flip", False))
        positions = list(range(1, len(labels) + 1))

        col_map = {}
        if has_colour and colour_col:
            col_map = _plan_palette_for(self.plan, labels)

        if coord_flip:
            # draw horizontal boxes: value on y-axis (we already use ax.boxplot
            # with vert=False which plots y=values, positions on x) then swap ticks
            bp = ax.boxplot(values, vert=False, positions=positions,
                            patch_artist=True, showfliers=True,
                            medianprops=dict(color="black"))
            for patch, lab in zip(bp["boxes"], labels):
                patch.set_facecolor(col_map.get(lab, "#c9c9c9"))
                patch.set_alpha(0.6)
            rng = np.random.default_rng(int(self.plan.get("seed", 0)))
            for i, (k, v) in enumerate(zip(labels, values), 1):
                ys_j = rng.normal(i, 0.04, size=len(v))
                ax.scatter(v, ys_j, s=6, alpha=0.5, color="black", linewidths=0)
            ax.set_yticks(positions)
            ax.set_yticklabels(labels)
            ax.set_xlabel((self.plan.get("axis_labels") or {}).get("y") or str(y_col))
            ax.set_ylabel((self.plan.get("axis_labels") or {}).get("x") or str(x_col))
            self._add_significance(ax, positions, labels, groups, "y")
            self._add_legend(ax, col_map, colour_col)
            return self._finish(ax, fig, data, colour_col)

        bp = ax.boxplot(values, positions=positions, patch_artist=True,
                        showfliers=True, medianprops=dict(color="black"))
        for patch, lab in zip(bp["boxes"], labels):
            patch.set_facecolor(col_map.get(lab, "#c9c9c9"))
            patch.set_alpha(0.6)
        rng = np.random.default_rng(int(self.plan.get("seed", 0)))
        for i, (k, v) in enumerate(zip(labels, values), 1):
            xs_j = rng.normal(i, 0.04, size=len(v))
            ax.scatter(xs_j, v, s=6, alpha=0.5, color="black", linewidths=0)
        ax.set_xticks(positions)
        ax.set_xticklabels(labels)
        self._set_axes(ax, x_col, y_col)
        self._add_significance(ax, positions, labels, groups, "y")
        self._add_legend(ax, col_map, colour_col)
        return self._finish(ax, fig, data, colour_col)

    # --------------------------------------------------------------------- bar
    def _render_bar(self, ax, fig, data, x_col, y_col, colour_col,
                    has_colour, categorical_colour, cs=None):
        import numpy as np
        groups = {}
        for d in data:
            groups.setdefault(str(d["x"]), []).append(d["y"])
        order = (self.plan.get("group_order") or [])
        if order:
            labels = [str(o) for o in order if str(o) in groups]
            labels += [k for k in groups if k not in labels]
        else:
            labels = sorted(groups.keys())
        means = [float(np.mean(groups[k])) for k in labels]
        col_map = _plan_palette_for(self.plan, labels)
        ax.bar(labels, means, color=[col_map.get(k, "#1f77b4") for k in labels],
               alpha=0.75, edgecolor="black", linewidth=0.6)
        ax.set_xticklabels(labels, rotation=45, ha="right")
        self._set_axes(ax, x_col, y_col)
        self._add_significance(ax, list(range(len(labels))), labels, groups, "y")
        self._add_legend(ax, col_map, colour_col)
        return self._finish(ax, fig, data, colour_col)

    # ------------------------------------------------------------ significance
    def _add_significance(self, ax, positions, labels, groups, axis="y"):
        sig = self.plan.get("significance") or []
        if not sig:
            return
        coord_flip = bool(self.plan.get("coord_flip", False))
        pos = {lab: positions[i] for i, lab in enumerate(labels)}
        import numpy as np
        ymax = max([max(v) for v in groups.values()] or [0.0])
        span = max(ymax * 0.05, 0.1)
        level = 0
        for item in sig:
            a = str(item.get("group_a", ""))
            b = str(item.get("group_b", ""))
            if a not in pos or b not in pos:
                continue
            test = _two_sample_test(groups[a], groups[b],
                                    method=item.get("method", "t.test"))
            p = test.get("p_value")
            label = _p_label(p) if p is not None else "n.s."
            y = ymax + span * (level + 1)
            xa, xb = pos[a], pos[b]
            if coord_flip:
                ax.plot([y, y], [xa, xb], color="black", lw=1.0)
                ax.plot([y - span * 0.15, y, y], [xa, xa, xa], color="black", lw=1.0)
                ax.plot([y - span * 0.15, y, y], [xb, xb, xb], color="black", lw=1.0)
                ax.text(y + span * 0.2, (xa + xb) / 2.0, label, ha="left", va="center",
                        fontsize=8)
            else:
                ax.plot([xa, xb], [y, y], color="black", lw=1.0)
                ax.plot([xa, xa, xa], [y - span * 0.15, y, y], color="black", lw=1.0)
                ax.plot([xb, xb, xb], [y - span * 0.15, y, y], color="black", lw=1.0)
                ax.text((xa + xb) / 2.0, y + span * 0.2, label, ha="center",
                        va="bottom", fontsize=8)
            level += 1
        if axis == "y":
            ax.set_ylim(None, ymax + span * (level + 1.2))

    # --------------------------------------------------------------- helpers
    def _cmap(self):
        import matplotlib.pyplot as plt
        name = self.plan.get("colormap", "viridis")
        try:
            return plt.get_cmap(name)
        except ValueError:
            return plt.get_cmap("viridis")

    def _add_legend(self, ax, col_map, colour_col):
        if not col_map or not (self.plan.get("legend") or {}).get("show", True):
            return
        import matplotlib.pyplot as plt
        handles = [plt.Line2D([0], [0], marker="o", color="w",
                              markerfacecolor=col_map[cat], markersize=6,
                              label=str(cat)) for cat in col_map]
        lg = (self.plan.get("legend") or {})
        ax.legend(handles=handles, title=lg.get("title") or str(colour_col or ""),
                  fontsize=7, loc=lg.get("position", "upper right"), frameon=False)

    def _set_axes(self, ax, x_col, y_col):
        x_lab = (self.plan.get("axis_labels") or {}).get("x") or str(x_col)
        y_lab = (self.plan.get("axis_labels") or {}).get("y") or str(y_col)
        ax.set_xlabel(x_lab)
        ax.set_ylabel(y_lab)
        if self.plan.get("xlim"):
            try:
                ax.set_xlim(*self.plan["xlim"])
            except Exception:
                pass
        if self.plan.get("ylim"):
            try:
                ax.set_ylim(*self.plan["ylim"])
            except Exception:
                pass

    def _finish(self, ax, fig, data, colour_col):
        import matplotlib.pyplot as plt
        # panel label only when the plan provides one
        panel_label = self.plan.get("panel_label") or ""
        if panel_label:
            ax.text(0.02, 0.98, panel_label, transform=ax.transAxes, fontsize=12,
                    fontweight="bold", va="top", ha="left")
        # title rendered ONLY when the plan explicitly supplies it (no debug titles)
        title = self.plan.get("title") or ""
        if title:
            ax.set_title(title, fontsize=10)
        fig.tight_layout()
        out_png = os.path.join(self.out_dir, self.baseline_name)
        fig.savefig(out_png)
        plt.close(fig)
        return {
            "status": "rendered",
            "baseline_origin": self.plan.get("baseline_origin")
                               or "SOURCE_DATA_RECONSTRUCTION_BASELINE",
            "exact_author_figure_code": bool(self.plan.get("exact_author_figure_code", False)),
            "reproduction_strategy": self.plan.get("reproduction_strategy", ""),
            "source_data_path": self.source_data_path,
            "selected_source_table": self.plan.get("selected_source_table", ""),
            "plot_type": self.plan.get("plot_type", "scatter"),
            "colour_mapping_applied": bool(colour_col),
            "coord_flip": bool(self.plan.get("coord_flip", False)),
            "significance_applied": bool(self.plan.get("significance")),
            "data_rows_used": len(data),
            "output_path": os.path.relpath(out_png, os.path.dirname(os.path.dirname(out_png))),
            "output_bytes": os.path.getsize(out_png) if os.path.isfile(out_png) else 0,
            "rendered_at": _now(),
            "note": "reconstruction baseline; visual style refinements remain G2/G3 review concerns",
        }


def render_semantic_baseline(source_data_path, plan, out_dir, baseline_name="baseline_rendered.png"):
    return SourceDataReconstructionBaseline(source_data_path, plan, out_dir,
                                            baseline_name=baseline_name).render()
