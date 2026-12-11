"""Static input-reference extractor for figure-code-mapping.

Builds a Figure -> plotting function -> data consumer -> loader/construction ->
input reference chain from author code, rather than grep-ing filenames.

Deterministic, static, read-only. Dynamic path construction is recorded with
expression evidence and marked UNRESOLVED when it cannot be statically resolved.
No guessing.
"""

import os
import re

REFERENCE_TYPES = [
    "FILE_PATH",
    "DIRECTORY",
    "OBJECT",
    "DATAFRAME",
    "ANNDATA",
    "R_OBJECT",
    "FUNCTION_OUTPUT",
    "GENERATED_INTERMEDIATE",
    "REMOTE_RESOURCE",
    "UNRESOLVED",
]

SCRIPT_EXT = {".r", ".rmd", ".rnw", ".py", ".ipynb"}

# loader call name -> (reference_type, language)
LOADER_MAP = {
    # R
    "read.csv": ("FILE_PATH", "R"),
    "read.csv2": ("FILE_PATH", "R"),
    "read.table": ("FILE_PATH", "R"),
    "read.delim": ("FILE_PATH", "R"),
    "read.delim2": ("FILE_PATH", "R"),
    "read_tsv": ("FILE_PATH", "R"),
    "read_csv": ("FILE_PATH", "R"),
    "read.delim.gz": ("FILE_PATH", "R"),
    "fread": ("FILE_PATH", "R"),
    "readxl::read_excel": ("FILE_PATH", "R"),
    "read_excel": ("FILE_PATH", "R"),
    "readRDS": ("R_OBJECT", "R"),
    "read_rds": ("R_OBJECT", "R"),
    "load": ("R_OBJECT", "R"),
    "source": ("R_OBJECT", "R"),
    "list.files": ("DIRECTORY", "R"),
    "Sys.glob": ("DIRECTORY", "R"),
    "file.exists": ("OBJECT", "R"),
    "dir.exists": ("DIRECTORY", "R"),
    # Python
    "pd.read_csv": ("FILE_PATH", "PYTHON"),
    "pd.read_table": ("FILE_PATH", "PYTHON"),
    "pd.read_excel": ("FILE_PATH", "PYTHON"),
    "pd.read_json": ("FILE_PATH", "PYTHON"),
    "np.load": ("FILE_PATH", "PYTHON"),
    "np.loadtxt": ("FILE_PATH", "PYTHON"),
    "np.genfromtxt": ("FILE_PATH", "PYTHON"),
    "open": ("FILE_PATH", "PYTHON"),
    "sc.read_h5ad": ("ANNDATA", "PYTHON"),
    "anndata.read_h5ad": ("ANNDATA", "PYTHON"),
    "read_h5ad": ("ANNDATA", "PYTHON"),
    "sc.read_10x_h5": ("ANNDATA", "PYTHON"),
    "sc.read_mtx": ("ANNDATA", "PYTHON"),
    "sc.read": ("ANNDATA", "PYTHON"),
    "pickle.load": ("R_OBJECT", "PYTHON"),
    "joblib.load": ("R_OBJECT", "PYTHON"),
    "pandas.read_csv": ("FILE_PATH", "PYTHON"),
    "pandas.read_table": ("FILE_PATH", "PYTHON"),
    "h5py.File": ("FILE_PATH", "PYTHON"),
    "os.path.join": ("OBJECT", "PYTHON"),
    "Path": ("FILE_PATH", "PYTHON"),
}

# ordered so longer names match first (pd.read_csv before read_csv)
LOADER_KEYS = sorted(LOADER_MAP, key=len, reverse=True)

# construction / write calls: deterministic transforms that PRODUCE an input
CONSTRUCTION_MAP = {
    # R
    "write.csv": "FILE_PATH",
    "write.table": "FILE_PATH",
    "write_tsv": "FILE_PATH",
    "write.csv2": "FILE_PATH",
    "saveRDS": "R_OBJECT",
    "save": "R_OBJECT",
    "fwrite": "FILE_PATH",
    # Python
    "to_csv": "FILE_PATH",
    "to_parquet": "FILE_PATH",
    "np.save": "FILE_PATH",
    "np.savetxt": "FILE_PATH",
    "json.dump": "FILE_PATH",
    "pd.DataFrame.to_csv": "FILE_PATH",
    "adata.write_h5ad": "ANNDATA",
    "write_h5ad": "ANNDATA",
    "pickle.dump": "R_OBJECT",
    "joblib.dump": "R_OBJECT",
}
CONSTRUCTION_KEYS = sorted(CONSTRUCTION_MAP, key=len, reverse=True)

# path constructor calls that build a path dynamically
PATH_BUILDERS = {
    "file.path": "R",
    "paste0": "R",
    "paste": "R",
    "sprintf": "R",
    "os.path.join": "PYTHON",
    "Path": "PYTHON",
    "str.format": "PYTHON",
    "f\"": "PYTHON",
    "f'": "PYTHON",
}

_URL_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")
_VAR_RE = re.compile(r"^[A-Za-z_.][A-Za-z0-9_.]*$")


def _ext(path):
    return os.path.splitext(path)[1].lower()


def _strip_literal(value):
    v = value.strip()
    if len(v) >= 2 and v[0] in "\"'" and v[-1] == v[0]:
        return v[1:-1]
    return v


def _is_remote(path):
    return bool(_URL_RE.match(path.strip())) or path.strip().startswith("gs://") \
        or path.strip().startswith("s3://") or path.strip().startswith("http")


def _resolve_relative(path, script_path):
    if os.path.isabs(path):
        return path
    base = os.path.dirname(script_path)
    return os.path.normpath(os.path.join(base, path))


class InputReference:
    def __init__(self, reference_id, logical_name, source_script, source_function,
                 access_expression, referenced_path_or_object, reference_type,
                 required_or_optional="required", construction_function="",
                 source_line=0, code_span=None, upstream_reference_ids=None,
                 downstream_consumer="", confidence=0.5, unresolved_reason="",
                 evidence_path=""):
        self.reference_id = reference_id
        self.logical_name = logical_name
        self.source_script = source_script
        self.source_function = source_function
        self.source_line = source_line
        self.code_span = code_span or {"start": source_line, "end": source_line}
        self.access_expression = access_expression
        self.referenced_path_or_object = referenced_path_or_object
        self.reference_type = reference_type
        self.required_or_optional = required_or_optional
        self.construction_function = construction_function
        self.upstream_reference_ids = upstream_reference_ids or []
        self.downstream_consumer = downstream_consumer or source_function
        self.confidence = confidence
        self.unresolved_reason = unresolved_reason
        self.evidence_path = evidence_path or source_script
        self.required_columns = []

    def to_dict(self):
        d = {
            "reference_id": self.reference_id,
            "logical_name": self.logical_name,
            "source_script": self.source_script,
            "source_function": self.source_function,
            "source_line": self.source_line,
            "code_span": self.code_span,
            "access_expression": self.access_expression,
            "referenced_path_or_object": self.referenced_path_or_object,
            "reference_type": self.reference_type,
            "required_or_optional": self.required_or_optional,
            "construction_function": self.construction_function,
            "upstream_reference_ids": self.upstream_reference_ids,
            "downstream_consumer": self.downstream_consumer,
            "evidence_path": self.evidence_path,
            "confidence": self.confidence,
            "unresolved_reason": self.unresolved_reason,
        }
        # backward-compatible fields consumed by InputResolutionSkill and historical mocks
        d["path"] = self.referenced_path_or_object or ""
        d["role"] = self._role()
        d["format"] = self._format()
        d["required_columns"] = self.required_columns
        return d

    def _role(self):
        if self.reference_type == "ANNDATA":
            return "figure_ready"
        if self.reference_type == "FILE_PATH":
            return "raw" if self.logical_name else ""
        return ""

    def _format(self):
        base = os.path.basename(self.referenced_path_or_object or "")
        ext = os.path.splitext(base)[1].lstrip(".")
        return ext.lower()


class ScriptAnalysis:
    def __init__(self, script_path, language):
        self.script_path = script_path
        self.language = language
        self.lines = []
        self.functions = {}          # name -> {"start": .., "end": .., "calls": []}
        self.defined_vars = {}       # name -> {"line": .., "expression": ..}
        self.loader_calls = []       # list of parsed call dicts
        self.construction_calls = [] # deterministic transforms that produce files
        self.current_function = ""
        self.brace_depth = 0
        self.guard_stack = []        # depth markers for if (file.exists(...)) blocks

    def parse(self):
        try:
            with open(self.script_path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            return self
        self.lines = text.splitlines()
        func_stack = []

        if self.language == "R":
            self._parse_r(text, func_stack)
        else:
            self._parse_py(text, func_stack)
        return self

    def _brace_guard_context(self):
        """Return True when inside an if (file.exists(...)) guard block."""
        return self.guard_stack and self.guard_stack[-1] > 0

    def _parse_r(self, text, func_stack):
        func_re = re.compile(
            r"^[ \t]*([A-Za-z_.][A-Za-z0-9_.]*)\s*(?:<-|=)\s*function\s*\(", re.M)
        for m in func_re.finditer(text):
            line_no = text[:m.start()].count("\n") + 1
            self.functions[m.group(1)] = {"start": line_no, "end": len(self.lines),
                                          "calls": []}
        # find current function per line (naive brace-free: nearest preceding function)
        func_starts = sorted([(v["start"], k) for k, v in self.functions.items()])
        for i, line in enumerate(self.lines, start=1):
            cur = ""
            for start, name in func_starts:
                if i >= start:
                    cur = name
                else:
                    break
            self.current_function = cur
            # defined vars
            vm = re.match(r"^[ \t]*([A-Za-z_.][A-Za-z0-9_.]*)\s*(?:<-|=)\s*(.+)$", line)
            if vm:
                self.defined_vars[vm.group(1)] = {"line": i, "expression": vm.group(2).strip()}
            self._update_guards(line)
            self._scan_loader_line(line, i, language="R")
            self._scan_construction_line(line, i, language="R")
            if cur:
                self.functions[cur]["calls"].append(i)

    def _update_guards(self, line):
        """Track if (file.exists(...)) guard blocks by brace depth."""
        opens = line.count("{")
        closes = line.count("}")
        in_guard = bool(self.guard_stack and self.guard_stack[-1] > 0)
        if ("file.exists" in line or "file.exists" in line) and opens:
            # enter guard block at this depth
            self.guard_stack.append(self.brace_depth + opens - closes)
        self.brace_depth += opens - closes
        if self.brace_depth < 0:
            self.brace_depth = 0
        # pop guard markers whose brace depth has closed
        while self.guard_stack and self.guard_stack[-1] > 0 \
                and self.brace_depth < self.guard_stack[-1]:
            self.guard_stack.pop()

    def _parse_py(self, text, func_stack):
        func_re = re.compile(
            r"^[ \t]*def[ \t]+([A-Za-z_][A-Za-z0-9_]*)\s*\(", re.M)
        for m in func_re.finditer(text):
            line_no = text[:m.start()].count("\n") + 1
            self.functions[m.group(1)] = {"start": line_no, "end": len(self.lines),
                                          "calls": []}
        func_starts = sorted([(v["start"], k) for k, v in self.functions.items()])
        for i, line in enumerate(self.lines, start=1):
            cur = ""
            for start, name in func_starts:
                if i >= start:
                    cur = name
                else:
                    break
            self.current_function = cur
            vm = re.match(r"^[ \t]*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)$", line)
            if vm and "def " not in vm.group(2):
                self.defined_vars[vm.group(1)] = {"line": i, "expression": vm.group(2).strip()}
            self._scan_loader_line(line, i, language="PYTHON")
            self._scan_construction_line(line, i, language="PYTHON")
            if cur:
                self.functions[cur]["calls"].append(i)

    def _scan_construction_line(self, line, i, language):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            return
        for key in CONSTRUCTION_KEYS:
            if key not in stripped:
                continue
            if key.startswith("f\"") or key.startswith("f'"):
                continue
            idx = stripped.find(key)
            if idx > 0 and stripped[:idx].strip().startswith("#"):
                continue
            after = stripped[idx + len(key):]
            m = re.match(r"\s*\(?\s*([^,)\s]+)", after)
            arg = m.group(1) if m else ""
            # target path: the first quoted string literal in the call expression
            target = ""
            for qm in re.finditer(r"[\"']([^\"']+)[\"']", after):
                target = qm.group(1)
                break
            self.construction_calls.append({
                "constructor": key,
                "language": language,
                "line": i,
                "function": self.current_function,
                "expression": stripped.strip(),
                "raw_arg": target or arg,
            })
            return

    def _scan_loader_line(self, line, i, language):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            return
        for key in LOADER_KEYS:
            if key not in stripped:
                continue
            ref_type, lang = LOADER_MAP[key]
            if lang != language:
                continue
            # skip comment-only occurrence
            idx = stripped.find(key)
            if idx > 0 and stripped[:idx].strip().startswith("#"):
                continue
            if key in ("os.path.join", "Path", "file.path", "paste0", "paste", "sprintf"):
                # treat as dynamic path construction - record as object/expression
                self._record_dynamic_path(key, stripped, i, language)
                continue
            call = self._parse_call(key, stripped, i, ref_type, language)
            if call:
                self.loader_calls.append(call)
            return  # one loader per line (first match wins)

    def _parse_call(self, key, line, i, ref_type, language):
        expr = line
        # locate call name occurrence
        idx = line.find(key)
        after = line[idx + len(key):]
        # first argument (keep raw text, including quotes, for literal detection)
        arg = ""
        m = re.match(r"\s*\(?\s*([^,)\s]+)", after)
        if m:
            arg = m.group(1)
        return {
            "loader": key,
            "language": language,
            "line": i,
            "function": self.current_function,
            "expression": expr.strip(),
            "raw_arg": arg,
            "reference_type": ref_type,
            "unresolved_reason": "",
            "optional": self._brace_guard_context(),
        }

    def _record_dynamic_path(self, key, line, i, language):
        # dynamic path builder: capture expression for evidence, mark unresolved
        self.loader_calls.append({
            "loader": key,
            "language": language,
            "line": i,
            "function": self.current_function,
            "expression": line.strip(),
            "raw_arg": "",
            "reference_type": "UNRESOLVED",
            "unresolved_reason": "dynamic path construction via %s; not statically resolvable"
                                 % key,
        })

    def resolve_arg(self, arg):
        """Resolve an argument that is a variable reference or literal.

        Returns (resolved_value, confidence, unresolved_reason).
        """
        if not arg:
            return ("", 0.0, "empty argument")
        if _is_remote(arg):
            return (arg, 1.0, "")
        stripped = arg.strip()
        if len(stripped) >= 2 and stripped[0] in "\"'" and stripped[-1] == stripped[0]:
            # quoted string literal
            literal = stripped[1:-1]
            if _is_remote(literal):
                return (literal, 1.0, "")
            return (literal, 1.0, "")
        if not _VAR_RE.match(stripped):
            # non-quoted, non-variable expression (path builder, concatenation, ...)
            return ("", 0.0, "non-literal expression cannot be resolved statically")
        var = self.defined_vars.get(stripped)
        if not var:
            return ("", 0.0, "variable %r not defined in analyzed script" % stripped)
        expr = var["expression"]
        # try to resolve the var's expression as a literal
        literal = _strip_literal(expr)
        if literal and literal != expr:
            return (literal, 0.9, "")
        # maybe it is an os.path.join / file.path expression
        if any(b in expr for b in ("os.path.join", "file.path", "paste0")):
            return ("", 0.0, "variable %r built by dynamic path constructor" % stripped)
        if _is_remote(expr):
            return (expr, 0.8, "")
        return ("", 0.0, "variable %r expression not statically resolvable" % stripped)


class InputReferenceExtractor:
    """Extracts input_references from an author code tree for a figure."""

    def __init__(self, code_root, figure_id="", panel_id="", script_path=None):
        self.code_root = code_root
        self.figure_id = figure_id or ""
        self.panel_id = panel_id or ""
        self.script_path = script_path
        self.analyses = {}
        self.references = []

    def _candidate_scripts(self):
        if self.script_path and os.path.isfile(self.script_path):
            return [self.script_path]
        if not self.code_root or not os.path.isdir(self.code_root):
            return []
        from .skills import _figure_tokens, SCRIPT_EXT as SKILL_SCRIPT_EXT
        tokens = _figure_tokens(self.figure_id)
        hits = []
        for root, _, files in os.walk(self.code_root):
            for fn in files:
                if _ext(fn) not in SCRIPT_EXT:
                    continue
                base = fn.lower()
                if any(tok in base for tok in tokens):
                    hits.append(os.path.join(root, fn))
        if not hits:
            # fallback: any script referencing figure id digits or plot keywords
            for root, _, files in os.walk(self.code_root):
                for fn in files:
                    if _ext(fn) not in SCRIPT_EXT:
                        continue
                    hits.append(os.path.join(root, fn))
        return sorted(hits)

    def _language_of(self, path):
        return "PYTHON" if path.lower().endswith((".py", ".ipynb")) else "R"

    def analyze_script(self, path):
        rel = os.path.relpath(path, self.code_root) if self.code_root else path
        analysis = ScriptAnalysis(rel, self._language_of(path))
        # analyze against the real file on disk
        real_script = path
        script_analysis = ScriptAnalysis(real_script, analysis.language)
        script_analysis.parse()
        script_analysis.rel_script = rel
        return script_analysis

    def extract(self):
        scripts = self._candidate_scripts()
        refs = []
        rid = 0
        for sp in scripts:
            analysis = self.analyze_script(sp)
            self.analyses[analysis.rel_script] = analysis
            for call in analysis.loader_calls:
                rid += 1
                reference_id = "ir_%04d" % rid
                resolved, conf, reason = analysis.resolve_arg(call["raw_arg"])
                if call["reference_type"] == "UNRESOLVED":
                    ref = InputReference(
                        reference_id, "", analysis.rel_script,
                        call["function"], call["expression"], "",
                        "UNRESOLVED", required_or_optional="required",
                        construction_function=call["loader"],
                        source_line=call["line"],
                        confidence=0.0, unresolved_reason=call["unresolved_reason"],
                        evidence_path=analysis.rel_script)
                elif not resolved:
                    ref = InputReference(
                        reference_id, "", analysis.rel_script,
                        call["function"], call["expression"], call["raw_arg"],
                        "UNRESOLVED", required_or_optional="required",
                        construction_function=call["loader"],
                        source_line=call["line"],
                        confidence=0.0, unresolved_reason=reason,
                        evidence_path=analysis.rel_script)
                else:
                    rel_resolved = _resolve_relative(resolved, analysis.rel_script)
                    ref_type = call["reference_type"]
                    if _is_remote(resolved):
                        ref_type = "REMOTE_RESOURCE"
                    logical = os.path.splitext(os.path.basename(resolved))[0] or "resource"
                    ref = InputReference(
                        reference_id, logical, analysis.rel_script,
                        call["function"], call["expression"], rel_resolved,
                        ref_type, required_or_optional=(
                            "optional" if call.get("optional") else "required"),
                        construction_function=call["loader"],
                        source_line=call["line"],
                        confidence=conf, unresolved_reason="",
                        evidence_path=analysis.rel_script)
                refs.append(ref)
        self.references = refs
        return [r.to_dict() for r in refs]

    def extract_for_mapping(self, existing_mapping=None, known_inputs=None):
        """Returns input_references list plus a resolved authoritative script."""
        refs = self.extract()
        scripts = self._candidate_scripts()
        authoritative = None
        if self.script_path:
            authoritative = self.script_path
        elif scripts:
            authoritative = scripts[0]
        mapping = dict(existing_mapping or {})
        mapping["input_references"] = refs
        return mapping, authoritative
