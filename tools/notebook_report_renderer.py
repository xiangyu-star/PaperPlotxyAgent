"""Dual-mode OmicsForge bilingual manual renderer for PaperPlotxyAgent.

Responsibilities:
1. Extract the verbatim OmicsForge reading theme block
   (`<style id="omicsforge-report-reading-theme">...</script>`) from the
   protected Skill templates (`assets/protected-template/Report_{cn,en}.Rmd.template`)
   without ever mutating the protected templates.
2. For Python packages (`*_cn.ipynb` / `*_en.ipynb`):
   - Execute code cells in an isolated Python subprocess (`python -B`, `MPLBACKEND=Agg`,
     `cwd=package_dir`) and persist executed outputs back into the `.ipynb`.
   - Render Markdown + executed code/table/image outputs into a self-contained offline
     HTML manual with base64-inlined images, `report_style.css`, exact OmicsForge DOM
     structure (`#header`, `#TOC`, `.toc-content`, `.section.level1/2`), and the
     verbatim OmicsForge reading theme CSS/JS layer.
3. For R packages (`*_cn.Rmd` / `*_en.Rmd`):
   - Provide `ensure_rmd_has_omicsforge_theme` so rendered R Markdown HTML always
     preserves the latest OmicsForge reading theme layer.
"""
from __future__ import annotations

import base64
import datetime as _dt
import html as _html
import json
import mimetypes
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import markdown as _md


OMICSFORGE_THEME_MARKER = '<style id="omicsforge-report-reading-theme">'

_EXEC_HARNESS = r"""
import ast
import base64
import contextlib
import io
import json
import sys
import traceback

nb_path = sys.argv[1]
with open(nb_path, "r", encoding="utf-8") as fh:
    nb = json.load(fh)

ns = {"__name__": "__main__"}
exec_count = 0
errors = []
_current_outputs = None

def _emit_rich_object(obj, outputs_list):
    data = {}
    if hasattr(obj, "_repr_png_") and callable(obj._repr_png_):
        try:
            raw = obj._repr_png_()
            if isinstance(raw, bytes):
                data["image/png"] = base64.b64encode(raw).decode("ascii")
            elif isinstance(raw, str) and raw.strip():
                data["image/png"] = raw.strip()
        except Exception:
            pass
    if "image/png" not in data and hasattr(obj, "_repr_jpeg_") and callable(obj._repr_jpeg_):
        try:
            raw = obj._repr_jpeg_()
            if isinstance(raw, bytes):
                data["image/jpeg"] = base64.b64encode(raw).decode("ascii")
        except Exception:
            pass
    if hasattr(obj, "_repr_html_") and callable(obj._repr_html_):
        try:
            html_repr = obj._repr_html_()
            if isinstance(html_repr, str) and html_repr.strip():
                data["text/html"] = html_repr.splitlines(keepends=True)
        except Exception:
            pass
    if not data:
        data["text/plain"] = repr(obj).splitlines(keepends=True)
    outputs_list.append({"output_type": "display_data", "data": data, "metadata": {}})

try:
    import IPython.display as _ipydisp
    def _captured_display(*objs, **kwargs):
        if _current_outputs is not None:
            for obj in objs:
                _emit_rich_object(obj, _current_outputs)
    _ipydisp.display = _captured_display
    try:
        import IPython.core.display_functions as _ipydisp_fn
        _ipydisp_fn.display = _captured_display
    except Exception:
        pass
except Exception:
    pass

try:
    import matplotlib
    matplotlib.use("Agg", force=True)
    import matplotlib.pyplot as plt
except Exception:
    plt = None

for idx, cell in enumerate(nb.get("cells", [])):
    if cell.get("cell_type") != "code":
        continue
    src = "".join(cell.get("source", []))
    if not src.strip():
        cell["execution_count"] = None
        cell["outputs"] = []
        continue

    exec_count += 1
    cell["execution_count"] = exec_count
    outputs = []
    _current_outputs = outputs
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()

    try:
        tree = ast.parse(src, filename=f"<cell-{idx}>", mode="exec")
        last_expr = None
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            last_expr = ast.Expression(tree.body.pop().value)

        with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
            if tree.body:
                exec(compile(tree, f"<cell-{idx}>", "exec"), ns, ns)
            result = eval(compile(last_expr, f"<cell-{idx}>", "eval"), ns, ns) if last_expr is not None else None

        out_text = stdout_buf.getvalue()
        err_text = stderr_buf.getvalue()
        if out_text:
            outputs.append({"output_type": "stream", "name": "stdout", "text": out_text.splitlines(keepends=True)})
        if err_text:
            outputs.append({"output_type": "stream", "name": "stderr", "text": err_text.splitlines(keepends=True)})

        if result is not None:
            data = {}
            if hasattr(result, "_repr_html_") and callable(result._repr_html_):
                try:
                    html_repr = result._repr_html_()
                    if isinstance(html_repr, str) and html_repr.strip():
                        data["text/html"] = html_repr.splitlines(keepends=True)
                except Exception:
                    pass
            data["text/plain"] = repr(result).splitlines(keepends=True)
            outputs.append(
                {
                    "output_type": "execute_result",
                    "execution_count": exec_count,
                    "data": data,
                    "metadata": {},
                }
            )

        if plt is not None:
            for fignum in list(plt.get_fignums()):
                fig = plt.figure(fignum)
                buf = io.BytesIO()
                fig.savefig(buf, format="png", dpi=150, bbox_inches="tight")
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                outputs.append(
                    {
                        "output_type": "display_data",
                        "data": {"image/png": b64},
                        "metadata": {},
                    }
                )
                plt.close(fig)
    except Exception as exc:
        out_text = stdout_buf.getvalue()
        if out_text:
            outputs.append({"output_type": "stream", "name": "stdout", "text": out_text.splitlines(keepends=True)})
        tb_lines = traceback.format_exc().splitlines()
        outputs.append(
            {
                "output_type": "error",
                "ename": type(exc).__name__,
                "evalue": str(exc),
                "traceback": tb_lines,
            }
        )
        errors.append({"cell_index": idx, "ename": type(exc).__name__, "evalue": str(exc), "traceback": tb_lines[-8:]})

    cell["outputs"] = outputs

with open(nb_path, "w", encoding="utf-8") as fh:
    json.dump(nb, fh, indent=2, ensure_ascii=False)
    fh.write("\n")

print(json.dumps({"executed_cells": exec_count, "errors": errors}, ensure_ascii=False))
sys.exit(1 if errors else 0)
"""


def detect_locale(path: Path) -> str:
    stem = path.stem.lower()
    if stem.endswith("_cn") or stem.endswith("-cn") or stem.endswith("_zh"):
        return "cn"
    return "en"


def extract_omicsforge_theme_block(skill_dir: Path, locale: str) -> str:
    """Read the OmicsForge `<style id="omicsforge-report-reading-theme">...</script>` block."""
    loc = "cn" if locale.lower().startswith(("cn", "zh")) else "en"
    tpl_path = skill_dir / "assets" / "protected-template" / f"Report_{loc}.Rmd.template"
    if not tpl_path.is_file():
        raise FileNotFoundError(f"Protected report template missing: {tpl_path}")
    text = tpl_path.read_text(encoding="utf-8")
    idx = text.find(OMICSFORGE_THEME_MARKER)
    if idx < 0:
        raise ValueError(f"OmicsForge theme marker not found in {tpl_path}")
    css = (skill_dir / "scripts/compact_report.css").read_text(encoding="utf-8")
    layout = '<style id="plotxy-preview-layout">\n' + css + "</style>"
    return _parameter_behavior(text[idx:].strip(), skill_dir) + "\n" + layout


def _parameter_behavior(theme: str, skill_dir: Path) -> str:
    behavior = (skill_dir / "scripts/parameter_rows.js").read_text(encoding="utf-8")
    return theme.replace("const raw = pre.textContent, data = omicsforgeParseParameterTable(raw);",
                         behavior.strip())


def sync_package_report_style_css(package_dir: Path, skill_dir: Path) -> bool:
    """Ensure `package_dir/report_style.css` has the full GSEA-aligned CSS from the Skill template."""
    tpl_css = skill_dir / "assets" / "protected-template" / "report_style.css"
    if not tpl_css.is_file():
        return False
    target = package_dir / "report_style.css"
    if target.is_file() and target.stat().st_size:
        return False
    target.write_bytes(tpl_css.read_bytes())
    return True


def inspect_rendered_html_health(html_path: Path) -> dict[str, Any]:
    """Deterministic post-render HTML health check catching leaked raw HTML and missing theme CSS."""
    if not html_path.is_file():
        return {"ok": False, "error": f"HTML file missing: {html_path}"}
    text = html_path.read_text(encoding="utf-8", errors="replace")
    leak_re = re.compile(
        r"&lt;(?:table|thead|tbody|tr|td|th|button)\b|&lt;(?:span|div)\s+class=",
        re.I,
    )
    leaked_pre = [
        m.group(0)[:120]
        for m in re.finditer(r"<pre\b[^>]*>[\s\S]*?</pre>", text, re.I)
        if leak_re.search(m.group(0))
        # An escaped HTML literal in highlighted source is expected. Output
        # streams and tables still have to contain real rendered markup.
        and not re.match(r"""<pre\s+class=["']sourceCode\s+(?:python|r)["']>\s*<code\b""",
                         m.group(0), re.I)
    ]
    has_theme = "omicsforge-report-reading-theme" in text
    has_preview_css = ".figure-preview-header" in text and ".figure-preview-image" in text
    img_srcs = re.findall(r'<img\b[^>]*\bsrc="([^"]+)"', text, re.I)
    broken_imgs = [s for s in img_srcs if not s.startswith("data:image/") and not (html_path.parent / s).is_file()]
    issues: list[str] = []
    # Self-contained R reports bundle JS libraries which deliberately use
    # the replacement character when escaping selectors.
    markup = re.sub(r"<(script|style)\b[^>]*>.*?</\1>", "", text, flags=re.I | re.S)
    if "\ufffd" in markup or re.search(r"(?:<|&lt;)U\+[0-9A-F]{4,6}(?:>|&gt;)", markup):
        issues.append("Unicode conversion failed. Render from UTF-8 in a UTF-8 locale.")
    if leaked_pre:
        issues.append(
            f"Found {len(leaked_pre)} <pre> blocks with leaked raw HTML tags (do not emit indented htmltools::tags in results='asis'; use standard knitr::kable() or Markdown tables)."
        )
    if not has_theme:
        issues.append("Missing omicsforge-report-reading-theme style layer.")
    if not has_preview_css:
        issues.append("Missing GSEA .figure-preview-header / .figure-preview-image CSS rules.")
    if broken_imgs:
        issues.append(f"Unembedded or missing <img> sources: {broken_imgs[:4]}")
    return {
        "ok": len(issues) == 0,
        "leaked_html_pre_blocks": len(leaked_pre),
        "leaked_snippets": leaked_pre[:3],
        "has_omicsforge_theme": has_theme,
        "has_figure_preview_css": has_preview_css,
        "image_count": len(img_srcs),
        "broken_images": len(broken_imgs),
        "issues": issues,
    }


def ensure_rmd_has_omicsforge_theme(rmd_path: Path, skill_dir: Path, locale: str | None = None) -> bool:
    """Ensure an Rmd carries the compact reading theme without losing local content."""
    text = rmd_path.read_text(encoding="utf-8")
    loc = locale or detect_locale(rmd_path)
    theme_block = extract_omicsforge_theme_block(skill_dir, loc)
    # Never cut off user-authored trailing sections, closing fences or CSS.
    updated = _parameter_behavior(text, skill_dir)
    for tag, identifier in [("style", "omicsforge-report-reading-theme"),
                            ("script", "omicsforge-report-reading-behavior"),
                            ("style", "plotxy-preview-layout")]:
        pattern = rf"""<{tag}\b[^>]*\bid=["']{identifier}["'][^>]*>.*?</{tag}>"""
        block = re.search(pattern, theme_block, re.S)
        if not block:
            raise ValueError(f"Missing theme block {identifier}")
        existing = re.search(pattern, updated, re.S)
        if not existing:
            updated = updated.rstrip() + "\n\n```{=html}\n" + block.group() + "\n```\n"
        elif identifier == "plotxy-preview-layout":
            updated = updated[:existing.start()] + block.group() + updated[existing.end():]
    if updated == text:
        return False
    rmd_path.write_text(updated, encoding="utf-8")
    return True


def analysis_environment(*, r: bool = False) -> dict[str, str]:
    """Avoid passing model and source-control credentials to analysis subprocesses."""
    env = {k: v for k, v in os.environ.items()
            if not re.search(r"(?i)(?:API_?KEY|TOKEN|PASSWORD|SECRET|GIT_ASKPASS)$", k)}
    env.update(PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    # Windows R uses UCRT locale names. POSIX C.UTF-8 can silently fall
    # back to C and serialize Chinese characters as <U+....> in knitr.
    if r and os.name == "nt":
        env.update(LANG=".UTF-8", LC_ALL=".UTF-8", LC_CTYPE=".UTF-8")
    return env


def execute_notebook_inplace(ipynb_path: Path, timeout_seconds: int = 120) -> dict[str, Any]:
    """Execute all code cells of `ipynb_path` in `ipynb_path.parent` using `python -B`."""
    env = analysis_environment()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["MPLBACKEND"] = "Agg"
    env["PYTHONIOENCODING"] = "utf-8"

    proc = subprocess.run(
        [sys.executable, "-B", "-c", _EXEC_HARNESS, str(ipynb_path.resolve())],
        cwd=str(ipynb_path.parent.resolve()),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout_seconds,
    )
    payload: dict[str, Any] = {}
    if proc.stdout.strip():
        try:
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
        except ValueError:
            payload = {"raw_stdout": proc.stdout[:1000]}
    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "executed_cells": payload.get("executed_cells", 0),
        "errors": payload.get("errors", []),
        "stderr": proc.stderr[:1200],
    }


def _slugify(text: str, used: set[str]) -> str:
    plain = re.sub(r"<[^>]+>", "", text).strip().lower()
    slug = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "-", plain).strip("-")
    if not slug:
        slug = "section"
    candidate = slug
    suffix = 2
    while candidate in used:
        candidate = f"{slug}-{suffix}"
        suffix += 1
    used.add(candidate)
    return candidate


def _inline_local_images(html_fragment: str, base_dir: Path) -> str:
    """Replace relative `<img src="...">` paths with base64 data URIs for offline HTML."""
    img_pattern = re.compile(r"""(<img\b[^>]*?\bsrc\s*=\s*["'])([^"']+)(["'])""", re.IGNORECASE)

    def _replace(match: re.Match[str]) -> str:
        prefix, src, suffix = match.group(1), match.group(2), match.group(3)
        if src.startswith(("data:", "http://", "https://")):
            return match.group(0)
        rel = src.split("?", 1)[0].split("#", 1)[0]
        target = (base_dir / rel).resolve()
        try:
            target.relative_to(base_dir.resolve())
        except ValueError:
            return match.group(0)
        if not target.is_file():
            return match.group(0)
        mime, _ = mimetypes.guess_type(target.name)
        mime = mime or "image/png"
        b64 = base64.b64encode(target.read_bytes()).decode("ascii")
        return f"{prefix}data:{mime};base64,{b64}{suffix}"

    return img_pattern.sub(_replace, html_fragment)


_PY_KW = {
    "False", "None", "True", "and", "as", "assert", "async", "await", "break",
    "class", "continue", "def", "del", "elif", "else", "except", "finally",
    "for", "from", "global", "if", "import", "in", "is", "lambda", "nonlocal",
    "not", "or", "pass", "raise", "return", "try", "while", "with", "yield",
}
_PY_TOKEN_RE = re.compile(
    r"(?P<co>#[^\n]*)"
    r"|(?P<st>\"\"\"[\s\S]*?\"\"\"|'''[\s\S]*?'''|\"(?:\\.|[^\"\\\n])*\"|'(?:\\.|[^'\\\n])*')"
    r"|(?P<num>\b\d+(?:\.\d+)?(?:[eE][+-]?\d+)?\b)"
    r"|(?P<id>\b[A-Za-z_][A-Za-z0-9_]*\b)"
)


def _highlight_source(code: str, lang: str) -> str:
    """Lightweight tokenizer mapping Python/Bash/JSON tokens to OmicsForge syntax classes."""
    lang_low = (lang or "").lower()
    if lang_low in {"python", "py"}:
        out: list[str] = []
        pos = 0
        for m in _PY_TOKEN_RE.finditer(code):
            if m.start() > pos:
                out.append(_html.escape(code[pos : m.start()]))
            tok = m.group(0)
            esc = _html.escape(tok)
            kind = m.lastgroup
            if kind == "co":
                out.append(f'<span class="co">{esc}</span>')
            elif kind == "st":
                out.append(f'<span class="st">{esc}</span>')
            elif kind == "num":
                out.append(f'<span class="dv">{esc}</span>')
            elif kind == "id":
                if tok in _PY_KW:
                    out.append(f'<span class="kw">{esc}</span>')
                elif m.end() < len(code) and code[m.end() : m.end() + 1] == "(":
                    out.append(f'<span class="fu">{esc}</span>')
                else:
                    out.append(esc)
            pos = m.end()
        if pos < len(code):
            out.append(_html.escape(code[pos:]))
        return "".join(out)
    return _html.escape(code)


def _render_markdown_block(md_text: str) -> str:
    rendered = _md.markdown(
        md_text,
        extensions=["tables", "fenced_code", "sane_lists", "attr_list", "md_in_html"],
    )

    _SOURCE_LANGS = {"python", "py", "r", "bash", "sh", "shell", "json", "javascript", "js", "yaml", "yml", "toml", "sql"}

    def _enhance_fenced(m: re.Match[str]) -> str:
        lang = m.group(1)
        raw_code = _html.unescape(m.group(2))
        if lang.lower() not in _SOURCE_LANGS:
            # Keep ```text / ```plain as light OmicsForge output panels (matching GSEA_cn.html)
            return f'<pre class="{lang}"><code>{_html.escape(raw_code)}</code></pre>'
        highlighted = _highlight_source(raw_code, lang)
        return f'<pre class="sourceCode {lang}"><code class="sourceCode language-{lang}">{highlighted}</code></pre>'

    rendered = re.sub(
        r'<pre><code class="language-([a-zA-Z0-9_+-]+)">([\s\S]*?)</code></pre>',
        _enhance_fenced,
        rendered,
    )
    return rendered


def _render_code_cell(cell: dict[str, Any]) -> str:
    parts: list[str] = []
    source = "".join(cell.get("source", [])).rstrip()
    tags = set((cell.get("metadata") or {}).get("tags") or [])
    hide_input = "hide-input" in tags or "remove-input" in tags
    if source and not hide_input:
        highlighted = _highlight_source(source, "python")
        parts.append(
            f'<pre class="sourceCode python"><code class="sourceCode language-python">{highlighted}</code></pre>'
        )

    for out in cell.get("outputs") or []:
        otype = out.get("output_type")
        if otype == "stream":
            txt = "".join(out.get("text", [])).rstrip("\n")
            if txt:
                parts.append(f"<pre><code>{_html.escape(txt)}</code></pre>")
        elif otype in {"execute_result", "display_data"}:
            data = out.get("data") or {}
            if "image/png" in data:
                b64 = data["image/png"]
                if isinstance(b64, list):
                    b64 = "".join(b64)
                b64 = b64.strip()
                parts.append(f'<p><img src="data:image/png;base64,{b64}" alt="Notebook output figure" /></p>')
            elif "image/jpeg" in data:
                b64 = data["image/jpeg"]
                if isinstance(b64, list):
                    b64 = "".join(b64)
                b64 = b64.strip()
                parts.append(f'<p><img src="data:image/jpeg;base64,{b64}" alt="Notebook output figure" /></p>')
            elif "text/html" in data:
                raw_html = data["text/html"]
                if isinstance(raw_html, list):
                    raw_html = "".join(raw_html)
                parts.append(f'<div class="nb-html-output">{raw_html}</div>')
            elif "text/plain" in data:
                txt = data["text/plain"]
                if isinstance(txt, list):
                    txt = "".join(txt)
                txt = txt.rstrip("\n")
                if txt:
                    parts.append(f"<pre><code>{_html.escape(txt)}</code></pre>")
        elif otype == "error":
            tb = "\n".join(out.get("traceback") or [f"{out.get('ename', 'Error')}: {out.get('evalue', '')}"])
            parts.append(f'<pre class="nb-error"><code>{_html.escape(tb)}</code></pre>')

    return "\n".join(parts)


def _split_markdown_by_headings(md_text: str) -> list[tuple[int, str]]:
    """Split a markdown cell into (level, text) chunks where level in {0, 1, 2}."""
    chunks: list[tuple[int, str]] = []
    buf: list[str] = []
    in_fence = False

    def _flush() -> None:
        nonlocal buf
        joined = "".join(buf).strip()
        if joined:
            chunks.append((0, joined))
        buf = []

    for line in md_text.splitlines(keepends=True):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            buf.append(line)
            continue
        if not in_fence:
            m1 = re.match(r"^# (.+?)\s*$", line)
            m2 = re.match(r"^## (.+?)\s*$", line)
            if m1:
                _flush()
                clean_title = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", m1.group(1).strip())
                chunks.append((1, clean_title or m1.group(1).strip()))
                continue
            if m2:
                _flush()
                clean_title = re.sub(r"^\d+(?:\.\d+)*\.?\s+", "", m2.group(1).strip())
                chunks.append((2, clean_title or m2.group(1).strip()))
                continue
        buf.append(line)
    _flush()
    return chunks


def _infer_header_metadata(nb: dict[str, Any], ipynb_path: Path, locale: str) -> dict[str, str]:
    pkg_dir = ipynb_path.parent
    meta = dict((nb.get("metadata") or {}).get("plotxy_report") or {})
    title = str(meta.get("title") or "").strip()
    date_str = str(meta.get("date") or _dt.date.today().isoformat()).strip()
    if not title:
        title = ipynb_path.stem.rsplit("_", 1)[0].replace("_", " ")
    return {"title": title, "date": date_str}


def render_ipynb_to_omicsforge_html(
    ipynb_path: Path,
    html_path: Path,
    skill_dir: Path,
    locale: str | None = None,
    execute: bool = True,
    timeout_seconds: int = 120,
) -> dict[str, Any]:
    """Execute a Python `.ipynb` manual and render a self-contained OmicsForge HTML report."""
    ipynb_path = ipynb_path.resolve()
    html_path = html_path.resolve()
    loc = locale or detect_locale(ipynb_path)

    exec_info: dict[str, Any] = {"ok": True, "executed_cells": 0, "errors": []}
    if execute:
        exec_info = execute_notebook_inplace(ipynb_path, timeout_seconds=timeout_seconds)
        if not exec_info["ok"]:
            return {
                "ok": False,
                "ipynb": ipynb_path.name,
                "html": str(html_path),
                "execution": exec_info,
                "error": f"Notebook execution failed in {ipynb_path.name}",
            }

    nb = json.loads(ipynb_path.read_text(encoding="utf-8"))
    header = _infer_header_metadata(nb, ipynb_path, loc)

    # Walk cells and group into numbered H1 / H2 sections matching rmarkdown + tocify DOM
    used_ids: set[str] = set()
    preamble_html: list[str] = []
    sections: list[dict[str, Any]] = []
    current_h1: dict[str, Any] | None = None
    current_h2: dict[str, Any] | None = None
    h1_num = 0
    h2_num = 0

    def _append_body(fragment: str) -> None:
        if not fragment.strip():
            return
        if current_h2 is not None:
            current_h2["body"].append(fragment)
        elif current_h1 is not None:
            current_h1["body"].append(fragment)
        else:
            preamble_html.append(fragment)

    def _start_subsection(text: str) -> None:
        nonlocal current_h1, current_h2, h1_num, h2_num
        if current_h1 is None:
            h1_num += 1
            current_h1 = {"id": _slugify("overview", used_ids), "num": str(h1_num),
                          "title": "Overview", "body": [], "subs": []}
            sections.append(current_h1)
        h2_num += 1
        current_h2 = {"id": _slugify(text, used_ids), "num": f"{h1_num}.{h2_num}",
                      "title": text, "body": []}
        current_h1["subs"].append(current_h2)

    for cell in nb.get("cells") or []:
        ctype = cell.get("cell_type")
        if ctype == "markdown":
            md_src = "".join(cell.get("source") or [])
            for level, text in _split_markdown_by_headings(md_src):
                if level == 1:
                    h1_num += 1
                    h2_num = 0
                    sec_id = _slugify(text, used_ids)
                    current_h1 = {"id": sec_id, "num": str(h1_num), "title": text, "body": [], "subs": []}
                    sections.append(current_h1)
                    current_h2 = None
                elif level == 2:
                    _start_subsection(text)
                else:
                    _append_body(_render_markdown_block(text))
        elif ctype == "code":
            # The notebook template emits one rich output per parameter group.
            # Promote its heading exactly as for Markdown, keeping other rich
            # outputs (notably the chapter 8 preview header) intact.
            _append_body(_render_code_cell({**cell, "outputs": []}))
            for output in cell.get("outputs") or []:
                data = output.get("data") or {}
                raw = "".join(data.get("text/html") or [])
                heading = re.match(r"\s*<h2>([^<]+)</h2>\s*(?=<pre\s+data-parameter-rows=)", raw)
                if heading and h1_num == 6 and output.get("output_type") in {"display_data", "execute_result"}:
                    title = _html.unescape(heading[1]).strip()
                    if title:
                        _start_subsection(title)
                        output = {**output, "data": {**data, "text/html": raw[heading.end():]}}
                _append_body(_render_code_cell({"outputs": [output]}))

    # Build TOC matching tocify DOM expected by OmicsForge reading theme
    toc_parts: list[str] = []
    for sec in sections:
        toc_parts.append('<ul class="tocify-header list-group">')
        toc_parts.append(
            f'<li class="tocify-item list-group-item" data-unique="{_html.escape(sec["id"])}">'
            f'<span class="header-section-number">{sec["num"]}</span> {_html.escape(sec["title"])}</li>'
        )
        if sec["subs"]:
            toc_parts.append('<ul class="tocify-subheader list-group" data-tag="2">')
            for sub in sec["subs"]:
                toc_parts.append(
                    f'<li class="tocify-item list-group-item" data-unique="{_html.escape(sub["id"])}">'
                    f'<span class="header-section-number">{sub["num"]}</span> {_html.escape(sub["title"])}</li>'
                )
            toc_parts.append("</ul>")
        toc_parts.append("</ul>")
    toc_html = "\n".join(toc_parts)

    # Build content HTML matching rmarkdown section.level1 / section.level2 DOM
    body_parts: list[str] = list(preamble_html)
    for sec in sections:
        sec_html = [
            f'<div id="{_html.escape(sec["id"])}" class="section level1">',
            f'<h1><span class="header-section-number">{sec["num"]}</span> {_html.escape(sec["title"])}</h1>',
            *sec["body"],
        ]
        for sub in sec["subs"]:
            sec_html.append(f'<div id="{_html.escape(sub["id"])}" class="section level2">')
            sec_html.append(
                f'<h2><span class="header-section-number">{sub["num"]}</span> {_html.escape(sub["title"])}</h2>'
            )
            sec_html.extend(sub["body"])
            sec_html.append("</div>")
        sec_html.append("</div>")
        body_parts.append("\n".join(sec_html))

    content_html = _inline_local_images("\n\n".join(body_parts), ipynb_path.parent)

    # Load base report_style.css
    local_css = ipynb_path.parent / "report_style.css"
    fallback_css = skill_dir / "assets" / "protected-template" / "report_style.css"
    css_path = local_css if local_css.is_file() else fallback_css
    base_css = css_path.read_text(encoding="utf-8") if css_path.is_file() else ""

    # Load verbatim OmicsForge reading theme CSS + JS
    omicsforge_theme = extract_omicsforge_theme_block(skill_dir, loc)

    # Native click-to-scroll handler for TOC items (replaces jQuery tocify click binding)
    toc_nav_bridge = """<script id="plotxy-ipynb-toc-bridge">
(() => {
  const bind = () => {
    const toc = document.getElementById('TOC');
    if (!toc || toc.dataset.plotxyBound) return;
    toc.dataset.plotxyBound = '1';
    toc.addEventListener('click', event => {
      const item = event.target.closest('.tocify-item');
      if (!item) return;
      const key = item.dataset.unique || '';
      const target = key ? document.getElementById(key) : null;
      if (target) {
        const y = target.getBoundingClientRect().top + window.scrollY - 18;
        window.scrollTo({top: Math.max(0, y), behavior: 'smooth'});
        if (history.replaceState) history.replaceState(null, '', '#' + encodeURIComponent(key));
      }
    });
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bind, {once: true});
  else bind();
})();
</script>"""

    html_lang = "zh-CN" if loc == "cn" else "en"
    full_html = f"""<!DOCTYPE html>
<html lang="{html_lang}">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>{_html.escape(header["title"])}</title>
<style id="plotxy-bootstrap-reset">
*, *::before, *::after {{ box-sizing: border-box; }}
html {{ -webkit-text-size-adjust: 100%; }}
#TOC ul, #TOC li {{ list-style: none !important; margin: 0; padding: 0; }}
#TOC .list-group {{ padding-left: 0; margin-bottom: 0; }}
#TOC .list-group-item {{ position: relative; border: 0; }}
</style>
<style id="plotxy-report-base-style">
{base_css}
</style>
<style id="plotxy-gsea-preview-compat">
.nb-html-output .dataframe {{ width: 100%; border-collapse: collapse; }}
.nb-html-output .dataframe th, .nb-html-output .dataframe td {{ text-align: left; }}
</style>
</head>
<body>
<div class="container-fluid main-container">
  <div class="row">
    <div class="col-xs-12 col-sm-4 col-md-3">
      <div id="TOC" class="tocify">
{toc_html}
      </div>
    </div>
    <div class="toc-content col-xs-12 col-sm-8 col-md-9">
      <div id="header">
        <h1 class="title toc-ignore">{_html.escape(header["title"])}</h1>
        <h4 class="date">{_html.escape(header["date"])}</h4>
      </div>
{content_html}
    </div>
  </div>
</div>
{omicsforge_theme}
<style id="plotxy-omicsforge-width-align">
body .container-fluid.main-container > .row > .toc-content {{
  max-width: 960px !important;
}}
body #TOC {{
  width: 100% !important;
  box-sizing: border-box !important;
}}
#TOC .tocify-item {{
  box-sizing: border-box !important;
  width: 100% !important;
}}
#TOC .tocify-subheader .tocify-item {{
  padding: 6px 8px 6px 14px !important;
}}
.main-container .of-report-table {{
  overflow-x: auto !important;
}}
.main-container .of-report-table table {{
  width: max-content;
  min-width: 100%;
}}
.main-container .of-report-table th {{
  white-space: nowrap;
}}
.main-container .of-report-table td {{
  word-break: normal !important;
  overflow-wrap: normal !important;
  max-width: 340px;
}}
.main-container .of-report-table td:first-child {{
  white-space: nowrap;
}}
</style>
{toc_nav_bridge}
</body>
</html>
"""
    html_path.write_text(full_html, encoding="utf-8")
    return {
        "ok": True,
        "ipynb": ipynb_path.name,
        "html": str(html_path),
        "size_bytes": html_path.stat().st_size,
        "omicsforge_theme": "omicsforge-report-reading-theme" in full_html,
        "executed_cells": exec_info.get("executed_cells", 0),
        "sections": len(sections),
    }
