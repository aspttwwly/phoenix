"""Phoenix Mathematical Expression Understanding, Symbolic Audit & Multi-Format Math Engine.

Capabilities:
1. L1 Extraction:
   - Extract LaTeX formulas (`$$...$$`, `$...$`, `\\[...\\]`, `\\(...\\)`) from Markdown/text.
   - Parse native Word Office Math (`<m:oMath>` OMML XML) into canonical LaTeX.
   - Extract Excel cell formulas (`=...`).
2. L2 Symbolic Comprehension & Inverse Verification (SymPy):
   - Parse LaTeX equations & inequalities into SymPy ASTs (`variables`, `relation`, `simplified`).
   - Active boundary/counterexample scanning against contract constraints & candidate specs.
   - Cross-day symbol definition drift detection (`simplify(rhs_new - rhs_old) != 0`).
3. L3/L4 Output Bridges:
   - Convert LaTeX -> MathML -> native editable Word OMML (`<m:oMath>`).
   - Render complex LaTeX formulas & verification charts to crisp 300-DPI PNGs for PPTX/PDF/DOCX.
"""

from __future__ import annotations

import hashlib
import io
import math
import random
import re
from typing import Any

from lxml import etree

OMML_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"
W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_PREFIX = f"{{{OMML_NS}}}"
W_PREFIX = f"{{{W_NS}}}"

_GREEK_TO_ASCII = {
    "\\alpha": "alpha",
    "\\beta": "beta",
    "\\gamma": "gamma",
    "\\delta": "delta",
    "\\Delta": "Delta",
    "\\epsilon": "epsilon",
    "\\varepsilon": "epsilon",
    "\\zeta": "zeta",
    "\\eta": "eta",
    "\\theta": "theta",
    "\\vartheta": "theta",
    "\\iota": "iota",
    "\\kappa": "kappa",
    "\\lambda": "lam",
    "\\Lambda": "Lambda",
    "\\mu": "mu",
    "\\nu": "nu",
    "\\xi": "xi",
    "\\pi": "pi",
    "\\rho": "rho",
    "\\sigma": "sigma",
    "\\Sigma": "Sigma",
    "\\tau": "tau",
    "\\phi": "phi",
    "\\varphi": "phi",
    "\\chi": "chi",
    "\\psi": "psi",
    "\\omega": "omega",
    "\\Omega": "Omega",
}

_UNICODE_TO_LATEX = {
    "≤": r"\le ",
    "≥": r"\ge ",
    "≠": r"\ne ",
    "≈": r"\approx ",
    "×": r"\times ",
    "·": r"\cdot ",
    "÷": r"\div ",
    "±": r"\pm ",
    "∞": r"\infty ",
    "√": r"\sqrt",
    "∑": r"\sum ",
    "∫": r"\int ",
    "∂": r"\partial ",
    "α": r"\alpha ",
    "β": r"\beta ",
    "γ": r"\gamma ",
    "δ": r"\delta ",
    "Δ": r"\Delta ",
    "ε": r"\epsilon ",
    "η": r"\eta ",
    "θ": r"\theta ",
    "κ": r"\kappa ",
    "λ": r"\lambda ",
    "μ": r"\mu ",
    "ν": r"\nu ",
    "π": r"\pi ",
    "ρ": r"\rho ",
    "σ": r"\sigma ",
    "τ": r"\tau ",
    "φ": r"\phi ",
    "ω": r"\omega ",
    "Ω": r"\Omega ",
    "−": "-",
    "–": "-",
}

_RESERVED_SYMPY = {
    "sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh",
    "exp", "log", "ln", "sqrt", "abs", "Abs", "pi", "E", "oo", "min", "max",
    "Min", "Max", "floor", "ceiling",
}


def _normalize_unicode_math(s: str) -> str:
    out = s
    for uni, tex in _UNICODE_TO_LATEX.items():
        if uni in out:
            out = out.replace(uni, tex)
    return out


def _looks_like_currency(inner: str) -> bool:
    s = inner.strip()
    if not s:
        return True
    if re.fullmatch(r"\d+(?:[.,]\d+)?(?:\s*[kKmMbB%])?", s):
        return True
    if len(s) > 400:
        return True
    # Avoid capturing long Chinese prose between two unrelated dollar signs
    cjk_count = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
    if cjk_count > 6 and "\\" not in s:
        return True
    return False


def extract_latex_equations(text: str, *, source: str = "markdown") -> list[dict[str, Any]]:
    """Extract display and inline LaTeX equations from Markdown/text while filtering currency."""
    if not text:
        return []
    # Strip fenced code blocks so JSON/code snippets don't trigger false positives
    cleaned = re.sub(r"```.*?```", "\n", text, flags=re.DOTALL)
    found: list[tuple[str, bool, str]] = []
    seen: set[str] = set()

    def _add(raw_tex: str, display: bool, ctx: str) -> None:
        tex = " ".join(raw_tex.strip().split())
        if not tex or _looks_like_currency(tex):
            return
        # Ignore trivial single letters unless part of display equation or operator
        if not display and len(tex) <= 1 and tex.isalpha():
            return
        key = re.sub(r"\s+", "", tex)
        if key in seen:
            return
        seen.add(key)
        found.append((tex, display, ctx[:180]))

    # 1. Display $$...$$
    for m in re.finditer(r"\$\$(.*?)\$\$", cleaned, flags=re.DOTALL):
        _add(m.group(1), True, cleaned[max(0, m.start() - 40) : min(len(cleaned), m.end() + 40)])
    cleaned = re.sub(r"\$\$.*?\$\$", " ", cleaned, flags=re.DOTALL)

    # 2. Display \[...\]
    for m in re.finditer(r"\\\[(.*?)\\\]", cleaned, flags=re.DOTALL):
        _add(m.group(1), True, cleaned[max(0, m.start() - 40) : min(len(cleaned), m.end() + 40)])
    cleaned = re.sub(r"\\\[.*?\\\]", " ", cleaned, flags=re.DOTALL)

    # 3. Inline \(...\)
    for m in re.finditer(r"\\\((.*?)\\\)", cleaned, flags=re.DOTALL):
        _add(m.group(1), False, cleaned[max(0, m.start() - 30) : min(len(cleaned), m.end() + 30)])

    # 4. Inline $...$ (non-escaped)
    for m in re.finditer(r"(?<!\\)\$([^\$\r\n]{2,260}?)(?<!\\)\$", cleaned):
        _add(m.group(1), False, cleaned[max(0, m.start() - 30) : min(len(cleaned), m.end() + 30)])

    # Enrich each equation with SymPy analysis
    results: list[dict[str, Any]] = []
    for idx, (tex, display, ctx) in enumerate(found[:40], 1):
        rec = analyze_equation(tex, context=" ".join(ctx.split()), source=source, display=display)
        rec["eq_id"] = f"eq_{idx:02d}_{hashlib.sha256(tex.encode('utf-8')).hexdigest()[:6]}"
        results.append(rec)
    return results


# ── Balanced Brace Helper for LaTeX -> SymPy Translation ─────────────


def _extract_brace_group(s: str, pos: int) -> tuple[str, int] | None:
    while pos < len(s) and s[pos].isspace():
        pos += 1
    if pos >= len(s):
        return None
    if s[pos] != "{":
        # Single token (e.g. \frac 1 2 or \sqrt x)
        m = re.match(r"(\\[a-zA-Z]+|[a-zA-Z0-9])", s[pos:])
        if m:
            return m.group(1), pos + len(m.group(1))
        return None
    depth = 0
    start = pos + 1
    i = pos
    while i < len(s):
        if s[i] == "{":
            depth += 1
        elif s[i] == "}":
            depth -= 1
            if depth == 0:
                return s[start:i], i + 1
        i += 1
    return None


def _replace_frac_and_sqrt(s: str) -> str:
    # Iteratively rewrite \frac{a}{b}, \dfrac{a}{b}, \tfrac{a}{b}, \sqrt[n]{a}, \sqrt{a}
    out = s
    for _ in range(20):
        changed = False
        m_frac = re.search(r"\\(?:d|t)?frac\b", out)
        if m_frac:
            g1 = _extract_brace_group(out, m_frac.end())
            if g1:
                g2 = _extract_brace_group(out, g1[1])
                if g2:
                    num = _replace_frac_and_sqrt(g1[0])
                    den = _replace_frac_and_sqrt(g2[0])
                    out = out[: m_frac.start()] + f"(({num})/({den}))" + out[g2[1] :]
                    changed = True
                    continue
        m_sqrt = re.search(r"\\sqrt\b", out)
        if m_sqrt:
            idx = m_sqrt.end()
            while idx < len(out) and out[idx].isspace():
                idx += 1
            root_n = None
            if idx < len(out) and out[idx] == "[":
                end_b = out.find("]", idx)
                if end_b > idx:
                    root_n = out[idx + 1 : end_b].strip()
                    idx = end_b + 1
            g = _extract_brace_group(out, idx)
            if g:
                inner = _replace_frac_and_sqrt(g[0])
                rep = f"(({inner})**(1/({root_n})))" if root_n else f"sqrt({inner})"
                out = out[: m_sqrt.start()] + rep + out[g[1] :]
                changed = True
                continue
        if not changed:
            break
    return out


def _rewrite_powers_and_subscripts(s: str) -> str:
    # Unwrap simple braced bases before subscripts/superscripts: {P}_{in} -> P_{in}, {U}_{0}^{2} -> U_{0}^{2}
    out = re.sub(r"\{([A-Za-z][A-Za-z0-9]*)\}(?=[_^])", r"\1", s)
    # Rewrite subscripts: X_{max} -> X_max, X_0 -> X_0, \rho_{air} -> rho_air
    out = re.sub(r"([A-Za-z][A-Za-z0-9]*)_\{([A-Za-z0-9_,\s\\]+)\}", lambda m: f"{m.group(1)}_{re.sub(r'[^A-Za-z0-9]+', '_', m.group(2)).strip('_')}", out)
    out = re.sub(r"([A-Za-z][A-Za-z0-9]*)_([A-Za-z0-9])", r"\1_\2", out)
    # Rewrite braced exponents: ^{...} -> **(...)
    for _ in range(20):
        pos = out.find("^{")
        if pos < 0:
            break
        g = _extract_brace_group(out, pos + 1)
        if not g:
            break
        out = out[:pos] + f"**({g[0]})" + out[g[1] :]
    # Simple single-token exponent ^2 or ^n
    out = re.sub(r"\^([A-Za-z0-9])", r"**\1", out)
    out = out.replace("^", "**")
    return out


def latex_to_sympy_parts(latex: str) -> tuple[str, str, str]:
    """Convert a LaTeX equation/inequality into (lhs_expr_str, relation, rhs_expr_str)."""
    s = _normalize_unicode_math(latex.strip())
    # Strip formatting wrappers (\text{...}, \mathrm{...}, \mathbf{...}, \left, \right, spacing)
    s = re.sub(r"\\(?:text|mathrm|mathbf|mathit|operatorname)\{([^}]*)\}", lambda m: re.sub(r"\s+", "_", m.group(1).strip()), s)
    s = re.sub(r"\\(?:left|right|big|Big|bigg|Bigg)\b", "", s)
    s = re.sub(r"\\[,;:! ]", " ", s)
    s = s.replace(r"\quad", " ").replace(r"\qquad", " ")
    s = s.replace(r"\cdot", "*").replace(r"\times", "*").replace(r"\div", "/")
    s = s.replace(r"\approx", "=").replace(r"\equiv", "=").replace(r"\sim", "=")
    s = s.replace(r"\leqslant", "<=").replace(r"\leq", "<=").replace(r"\le", "<=")
    s = s.replace(r"\geqslant", ">=").replace(r"\geq", ">=").replace(r"\ge", ">=")
    s = s.replace(r"\ne", "!=").replace(r"\neq", "!=")
    s = s.replace(r"\ln", "log").replace(r"\log", "log").replace(r"\exp", "exp")
    for fn in ("sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh", "tanh", "min", "max"):
        s = re.sub(rf"\\{fn}\b", fn, s)
    for g_tex, g_asc in _GREEK_TO_ASCII.items():
        s = re.sub(re.escape(g_tex) + r"(?![A-Za-z])", f" {g_asc} ", s)
    s = _replace_frac_and_sqrt(s)
    s = _rewrite_powers_and_subscripts(s)
    # Replace remaining curly braces used as grouping with parentheses
    s = s.replace("{", "(").replace("}", ")")
    # Clean stray trailing punctuation
    s = s.strip().rstrip(".,;")

    # Split on top-level relation operator
    for rel in ("<=", ">=", "!=", "=", "<", ">"):
        if rel in s:
            parts = s.split(rel, 1)
            return parts[0].strip(), rel, parts[1].strip()
    return s, "expr", ""


def _parse_sympy_expr(expr_str: str):
    import sympy as sp
    from sympy.parsing.sympy_parser import (
        convert_xor,
        implicit_multiplication_application,
        parse_expr,
        standard_transformations,
    )

    if not expr_str or len(expr_str) > 360:
        raise ValueError("表达式为空或超长")
    # Protect known multi-char identifiers & subscripted names as explicit Symbols
    ident_tokens = set(re.findall(r"\b[A-Za-z][A-Za-z0-9_]*\b", expr_str))
    local_dict: dict[str, Any] = {
        "pi": sp.pi,
        "E": sp.E,
        "e": sp.E,
        "sin": sp.sin,
        "cos": sp.cos,
        "tan": sp.tan,
        "asin": sp.asin,
        "acos": sp.acos,
        "atan": sp.atan,
        "sinh": sp.sinh,
        "cosh": sp.cosh,
        "tanh": sp.tanh,
        "exp": sp.exp,
        "log": sp.log,
        "ln": sp.log,
        "sqrt": sp.sqrt,
        "abs": sp.Abs,
        "Abs": sp.Abs,
        "min": sp.Min,
        "max": sp.Max,
    }
    for tok in ident_tokens:
        if tok not in local_dict and tok not in _RESERVED_SYMPY:
            local_dict[tok] = sp.Symbol(tok, real=True)

    transforms = standard_transformations + (implicit_multiplication_application, convert_xor)
    return parse_expr(expr_str, local_dict=local_dict, transformations=transforms, evaluate=True)


def analyze_equation(
    latex: str,
    *,
    context: str = "",
    source: str = "markdown",
    display: bool = False,
) -> dict[str, Any]:
    """Parse a LaTeX equation into a rich structured record with SymPy AST comprehension."""
    tex = " ".join(str(latex or "").strip().split())
    lhs_s, rel, rhs_s = latex_to_sympy_parts(tex)
    complexity = (
        "complex"
        if any(k in tex for k in (r"\int", r"\sum", r"\partial", r"\matrix", r"\frac", r"\sqrt"))
        else ("moderate" if len(tex) > 20 or rel != "expr" else "simple")
    )
    record: dict[str, Any] = {
        "latex": tex,
        "display": display,
        "relation": rel,
        "lhs_raw": lhs_s,
        "rhs_raw": rhs_s,
        "lhs_sympy": "",
        "rhs_sympy": "",
        "simplified": "",
        "variables": [],
        "parse_ok": False,
        "parse_note": "",
        "complexity": complexity,
        "source": source,
        "context": context[:220],
        "verification": {"status": "SYMBOLIC_ONLY", "detail": "尚未绑定数值边界"},
    }
    try:
        import sympy as sp

        lhs_expr = _parse_sympy_expr(lhs_s)
        free_syms = {str(sym) for sym in lhs_expr.free_symbols}
        record["lhs_sympy"] = str(lhs_expr)
        if rel != "expr" and rhs_s:
            rhs_expr = _parse_sympy_expr(rhs_s)
            free_syms |= {str(sym) for sym in rhs_expr.free_symbols}
            record["rhs_sympy"] = str(rhs_expr)
            try:
                diff_simp = sp.simplify(lhs_expr - rhs_expr)
                record["simplified"] = f"{diff_simp} {rel} 0"
            except Exception:
                record["simplified"] = f"{lhs_expr} {rel} {rhs_expr}"
        else:
            try:
                record["simplified"] = str(sp.simplify(lhs_expr))
            except Exception:
                record["simplified"] = str(lhs_expr)
        record["variables"] = sorted(free_syms)
        record["parse_ok"] = True
        record["parse_note"] = f"SymPy 符号解析成功（识别 {len(free_syms)} 个自由变量）"
    except Exception as exc:
        # Still keep readable LaTeX + regex-inferred variable hints even for exotic calculus macros
        record["parse_ok"] = False
        record["parse_note"] = f"保留高阶 LaTeX 符号表示（{str(exc)[:90]}）"
        hints = sorted({t for t in re.findall(r"\b[A-Za-z][A-Za-z0-9_]{0,12}\b", lhs_s + " " + rhs_s) if t not in _RESERVED_SYMPY})
        record["variables"] = hints[:12]
    return record


# ── Active Symbolic & Numerical Boundary Audit ───────────────────────


def _build_numeric_env(contract: dict[str, Any] | None, candidate_spec: dict[str, Any] | None) -> tuple[dict[str, float], dict[str, tuple[float, float]]]:
    points: dict[str, float] = {}
    intervals: dict[str, tuple[float, float]] = {}

    if isinstance(candidate_spec, dict):
        for src in (candidate_spec, candidate_spec.get("metrics") if isinstance(candidate_spec.get("metrics"), dict) else {}):
            if not isinstance(src, dict):
                continue
            for k, v in src.items():
                if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)):
                    points[str(k)] = float(v)

    vcfg = (contract or {}).get("verifier_config") or {}
    for c in vcfg.get("constraints") or []:
        if not isinstance(c, dict):
            continue
        mk = str(c.get("metric") or "").strip()
        op = str(c.get("op") or "")
        if not mk:
            continue
        if op == "between" and c.get("low") is not None and c.get("high") is not None:
            intervals[mk] = (float(c["low"]), float(c["high"]))
        elif op in {"<=", "<"} and c.get("limit") is not None:
            lim = float(c["limit"])
            intervals[mk] = (0.0 if lim > 0 else lim * 2.0, lim)
        elif op in {">=", ">"} and c.get("limit") is not None:
            lim = float(c["limit"])
            intervals[mk] = (lim, lim * 3.0 if lim > 0 else lim + 1.0)
    return points, intervals


def audit_equations_against_contract(
    equations: list[dict[str, Any]],
    *,
    contract: dict[str, Any] | None = None,
    candidate_spec: dict[str, Any] | None = None,
    prev_equations: list[dict[str, Any]] | None = None,
    extra_bounds: dict[str, list[float]] | None = None,
) -> dict[str, Any]:
    """Run symbolic/numerical audit + counterexample hunting + cross-day symbol drift detection."""
    import sympy as sp

    points, intervals = _build_numeric_env(contract, candidate_spec)
    if isinstance(extra_bounds, dict):
        for k, pair in extra_bounds.items():
            if isinstance(pair, (list, tuple)) and len(pair) == 2:
                intervals[str(k)] = (float(pair[0]), float(pair[1]))

    # Index previous day's definitions: lhs_var -> (rhs_sympy_expr, raw_latex)
    prev_defs: dict[str, tuple[Any, str]] = {}
    for peq in prev_equations or []:
        if peq.get("parse_ok") and peq.get("relation") == "=" and peq.get("lhs_sympy") and peq.get("rhs_sympy"):
            lhs_key = peq["lhs_sympy"].strip()
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", lhs_key):
                try:
                    prev_defs[lhs_key] = (_parse_sympy_expr(peq["rhs_sympy"]), peq.get("latex", ""))
                except Exception:
                    pass

    drift_alerts: list[dict[str, Any]] = []
    counterexamples: list[dict[str, Any]] = []
    verified_count = 0
    audited: list[dict[str, Any]] = []

    rng = random.Random(20261207)

    for eq in equations:
        item = dict(eq)
        if not item.get("parse_ok"):
            audited.append(item)
            continue

        rel = item.get("relation", "expr")
        lhs_s = item.get("lhs_sympy", "")
        rhs_s = item.get("rhs_sympy", "")

        try:
            lhs_expr = _parse_sympy_expr(lhs_s)
            rhs_expr = _parse_sympy_expr(rhs_s) if rhs_s else None
        except Exception:
            audited.append(item)
            continue

        # 1) Cross-day symbol definition drift detection
        if rel == "=" and rhs_expr is not None and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", lhs_s):
            if lhs_s in prev_defs:
                old_rhs, old_tex = prev_defs[lhs_s]
                try:
                    diff = sp.simplify(rhs_expr - old_rhs)
                    if diff != 0:
                        alert = {
                            "symbol": lhs_s,
                            "prev_latex": old_tex,
                            "curr_latex": item["latex"],
                            "sympy_diff": str(diff),
                            "message": f"符号 `{lhs_s}` 跨日定义发生漂移：昨日 `{old_tex}` vs 今日 `{item['latex']}`（差值 `{diff}`）",
                        }
                        drift_alerts.append(alert)
                        item["verification"] = {"status": "DEFINITION_SYMBOL_DRIFT", "detail": alert["message"]}
                except Exception:
                    pass

        # 2) Equality numeric consistency check when all variables exist in candidate_spec
        if rel == "=" and rhs_expr is not None:
            rhs_vars = sorted(str(v) for v in rhs_expr.free_symbols)
            if lhs_s in points and rhs_vars and all(v in points for v in rhs_vars):
                subs = {sp.Symbol(v, real=True): points[v] for v in rhs_vars}
                try:
                    pred = float(rhs_expr.evalf(subs=subs))
                    actual = points[lhs_s]
                    rel_err = abs(pred - actual) / max(abs(actual), 1e-9)
                    if rel_err <= 0.05:
                        verified_count += 1
                        item["verification"] = {
                            "status": "NUMERIC_CONSISTENCY_OK",
                            "detail": f"公式计算值 {pred:.5g} 与实测 `{lhs_s}={actual:.5g}` 吻合（相对误差 {rel_err*100:.2f}%）",
                        }
                    else:
                        ce = {
                            "latex": item["latex"],
                            "predicted": round(pred, 6),
                            "actual": actual,
                            "rel_error_pct": round(rel_err * 100.0, 2),
                        }
                        counterexamples.append(ce)
                        item["verification"] = {
                            "status": "COUNTEREXAMPLE_FOUND",
                            "detail": f"数值自洽性矛盾：公式算得 {lhs_s}={pred:.5g}，但实测/申报值为 {actual:.5g}（偏差 {rel_err*100:.1f}%）",
                        }
                except Exception:
                    pass

        # 3) Inequality boundary & random counterexample hunter
        if rel in {"<=", ">=", "<", ">"} and rhs_expr is not None:
            all_vars = sorted({str(v) for v in (lhs_expr.free_symbols | rhs_expr.free_symbols)})
            if all_vars and all((v in intervals or v in points) for v in all_vars):
                sym_list = [sp.Symbol(v, real=True) for v in all_vars]
                try:
                    fn_diff = sp.lambdify(sym_list, lhs_expr - rhs_expr, modules=["math"])
                    # Build test grid: endpoints + midpoints + 60 random samples
                    sample_dicts: list[dict[str, float]] = []
                    # Exact spec point if available
                    if all(v in points for v in all_vars):
                        sample_dicts.append({v: points[v] for v in all_vars})
                    # Corner & midpoint samples
                    for mode in (0.0, 0.5, 1.0):
                        pt = {}
                        for v in all_vars:
                            if v in intervals:
                                lo, hi = intervals[v]
                                pt[v] = lo + mode * (hi - lo)
                            else:
                                pt[v] = points[v]
                        sample_dicts.append(pt)
                    for _ in range(60):
                        pt = {}
                        for v in all_vars:
                            if v in intervals:
                                lo, hi = intervals[v]
                                pt[v] = rng.uniform(lo, hi)
                            else:
                                pt[v] = points[v]
                        sample_dicts.append(pt)

                    violated_pt = None
                    worst_margin = None
                    for pt in sample_dicts:
                        args = [pt[v] for v in all_vars]
                        dval = float(fn_diff(*args))
                        if not math.isfinite(dval):
                            continue
                        ok = (
                            (rel == "<=" and dval <= 1e-9)
                            or (rel == "<" and dval < 0.0)
                            or (rel == ">=" and dval >= -1e-9)
                            or (rel == ">" and dval > 0.0)
                        )
                        margin = -dval if rel in {"<=", "<"} else dval
                        if worst_margin is None or margin < worst_margin:
                            worst_margin = margin
                        if not ok:
                            violated_pt = {k: round(val, 5) for k, val in pt.items()}
                            break

                    if violated_pt is not None:
                        ce = {"latex": item["latex"], "counterexample": violated_pt, "worst_margin": round(worst_margin or 0.0, 6)}
                        counterexamples.append(ce)
                        item["verification"] = {
                            "status": "COUNTEREXAMPLE_FOUND",
                            "detail": f"硬边界区间内捕获反例：{violated_pt}（裕度 {worst_margin:.4g} < 0）",
                        }
                    else:
                        verified_count += 1
                        item["verification"] = {
                            "status": "VERIFIED_ON_BOUNDS",
                            "detail": f"在 {len(sample_dicts)} 个硬边界端点与随机采样点上均成立（最小裕度 {worst_margin:.4g}）",
                        }
                except Exception:
                    pass

        audited.append(item)

    all_vars = sorted({v for eq in audited for v in (eq.get("variables") or [])})
    return {
        "equations": audited,
        "total_equations": len(audited),
        "parsed_count": sum(1 for eq in audited if eq.get("parse_ok")),
        "verified_count": verified_count,
        "counterexamples": counterexamples,
        "drift_alerts": drift_alerts,
        "all_variables": all_vars,
    }


# ── Word OMML (<m:oMath>) <-> LaTeX Bidirectional Conversion ─────────


def _local_tag(elem: Any) -> str:
    tag = str(getattr(elem, "tag", ""))
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def omml_element_to_latex(elem: Any) -> str:
    """Recursively convert a Word OMML `<m:oMath>` lxml element into clean LaTeX."""
    tag = _local_tag(elem)

    if tag == "t":
        return _normalize_unicode_math(elem.text or "")
    if tag == "r":
        return "".join(omml_element_to_latex(c) for c in elem if _local_tag(c) == "t")
    if tag in {"oMath", "oMathPara", "e", "num", "den", "sub", "sup", "deg", "fName", "lim"}:
        return "".join(omml_element_to_latex(c) for c in elem)
    if tag == "f":
        num = elem.find(f"{M_PREFIX}num")
        den = elem.find(f"{M_PREFIX}den")
        n_s = omml_element_to_latex(num) if num is not None else ""
        d_s = omml_element_to_latex(den) if den is not None else ""
        return rf"\frac{{{n_s}}}{{{d_s}}}"
    if tag == "rad":
        deg = elem.find(f"{M_PREFIX}deg")
        e = elem.find(f"{M_PREFIX}e")
        d_s = omml_element_to_latex(deg).strip() if deg is not None else ""
        e_s = omml_element_to_latex(e) if e is not None else ""
        return rf"\sqrt[{d_s}]{{{e_s}}}" if d_s else rf"\sqrt{{{e_s}}}"
    if tag == "sSup":
        e = elem.find(f"{M_PREFIX}e")
        sup = elem.find(f"{M_PREFIX}sup")
        base_s = omml_element_to_latex(e).strip() if e is not None else ""
        base_fmt = base_s if re.fullmatch(r"[A-Za-z0-9]+|\\[A-Za-z]+", base_s) else f"{{{base_s}}}"
        return f"{base_fmt}^{{{omml_element_to_latex(sup)}}}"
    if tag == "sSub":
        e = elem.find(f"{M_PREFIX}e")
        sub = elem.find(f"{M_PREFIX}sub")
        base_s = omml_element_to_latex(e).strip() if e is not None else ""
        base_fmt = base_s if re.fullmatch(r"[A-Za-z0-9]+|\\[A-Za-z]+", base_s) else f"{{{base_s}}}"
        return f"{base_fmt}_{{{omml_element_to_latex(sub)}}}"
    if tag == "sSubSup":
        e = elem.find(f"{M_PREFIX}e")
        sub = elem.find(f"{M_PREFIX}sub")
        sup = elem.find(f"{M_PREFIX}sup")
        base_s = omml_element_to_latex(e).strip() if e is not None else ""
        base_fmt = base_s if re.fullmatch(r"[A-Za-z0-9]+|\\[A-Za-z]+", base_s) else f"{{{base_s}}}"
        return f"{base_fmt}_{{{omml_element_to_latex(sub)}}}^{{{omml_element_to_latex(sup)}}}"
    if tag == "d":
        beg = "("
        end = ")"
        dpr = elem.find(f"{M_PREFIX}dPr")
        if dpr is not None:
            bc = dpr.find(f"{M_PREFIX}begChr")
            ec = dpr.find(f"{M_PREFIX}endChr")
            if bc is not None and bc.get(f"{M_PREFIX}val"):
                beg = bc.get(f"{M_PREFIX}val")
            if ec is not None and ec.get(f"{M_PREFIX}val"):
                end = ec.get(f"{M_PREFIX}val")
        inner = ", ".join(omml_element_to_latex(c) for c in elem if _local_tag(c) == "e")
        return rf"\left{beg}{inner}\right{end}"
    if tag == "nary":
        op = r"\sum"
        npr = elem.find(f"{M_PREFIX}naryPr")
        if npr is not None:
            ch = npr.find(f"{M_PREFIX}chr")
            if ch is not None and ch.get(f"{M_PREFIX}val"):
                op = _normalize_unicode_math(ch.get(f"{M_PREFIX}val")).strip()
        sub = elem.find(f"{M_PREFIX}sub")
        sup = elem.find(f"{M_PREFIX}sup")
        e = elem.find(f"{M_PREFIX}e")
        sub_s = f"_{{{omml_element_to_latex(sub)}}}" if sub is not None and omml_element_to_latex(sub).strip() else ""
        sup_s = f"^{{{omml_element_to_latex(sup)}}}" if sup is not None and omml_element_to_latex(sup).strip() else ""
        return f"{op}{sub_s}{sup_s} {omml_element_to_latex(e) if e is not None else ''}".strip()
    if tag == "func":
        fn = elem.find(f"{M_PREFIX}fName")
        e = elem.find(f"{M_PREFIX}e")
        fn_s = omml_element_to_latex(fn).strip() if fn is not None else ""
        e_s = omml_element_to_latex(e) if e is not None else ""
        return f"{fn_s}({e_s})"
    if tag == "m":
        rows = []
        for mr in elem.findall(f"{M_PREFIX}mr"):
            cells = [omml_element_to_latex(e) for e in mr.findall(f"{M_PREFIX}e")]
            rows.append(" & ".join(cells))
        return r"\begin{matrix}" + r" \\ ".join(rows) + r"\end{matrix}"
    return "".join(omml_element_to_latex(c) for c in elem)


def _omml_run(text: str) -> etree._Element:
    r = etree.Element(f"{M_PREFIX}r")
    t = etree.SubElement(r, f"{M_PREFIX}t")
    t.text = text
    return r


def _mathml_to_omml_nodes(node: etree._Element) -> list[etree._Element]:
    tag = _local_tag(node)
    if tag in {"mi", "mn", "mo", "mtext", "ms"}:
        txt = (node.text or "").strip()
        return [_omml_run(txt)] if txt else []
    if tag in {"math", "mrow", "mstyle", "mpadded", "semantics"}:
        out: list[etree._Element] = []
        for child in node:
            if _local_tag(child) == "annotation":
                continue
            out.extend(_mathml_to_omml_nodes(child))
        return out
    if tag == "mfrac":
        kids = list(node)
        if len(kids) >= 2:
            f = etree.Element(f"{M_PREFIX}f")
            num = etree.SubElement(f, f"{M_PREFIX}num")
            for x in _mathml_to_omml_nodes(kids[0]):
                num.append(x)
            den = etree.SubElement(f, f"{M_PREFIX}den")
            for x in _mathml_to_omml_nodes(kids[1]):
                den.append(x)
            return [f]
    if tag == "msqrt":
        rad = etree.Element(f"{M_PREFIX}rad")
        rpr = etree.SubElement(rad, f"{M_PREFIX}radPr")
        dh = etree.SubElement(rpr, f"{M_PREFIX}degHide")
        dh.set(f"{M_PREFIX}val", "1")
        etree.SubElement(rad, f"{M_PREFIX}deg")
        e = etree.SubElement(rad, f"{M_PREFIX}e")
        for c in node:
            for x in _mathml_to_omml_nodes(c):
                e.append(x)
        return [rad]
    if tag == "mroot":
        kids = list(node)
        if len(kids) >= 2:
            rad = etree.Element(f"{M_PREFIX}rad")
            deg = etree.SubElement(rad, f"{M_PREFIX}deg")
            for x in _mathml_to_omml_nodes(kids[1]):
                deg.append(x)
            e = etree.SubElement(rad, f"{M_PREFIX}e")
            for x in _mathml_to_omml_nodes(kids[0]):
                e.append(x)
            return [rad]
    if tag == "msup":
        kids = list(node)
        if len(kids) >= 2:
            el = etree.Element(f"{M_PREFIX}sSup")
            e = etree.SubElement(el, f"{M_PREFIX}e")
            for x in _mathml_to_omml_nodes(kids[0]):
                e.append(x)
            sup = etree.SubElement(el, f"{M_PREFIX}sup")
            for x in _mathml_to_omml_nodes(kids[1]):
                sup.append(x)
            return [el]
    if tag in {"msub", "munder"}:
        kids = list(node)
        if len(kids) >= 2:
            el = etree.Element(f"{M_PREFIX}sSub")
            e = etree.SubElement(el, f"{M_PREFIX}e")
            for x in _mathml_to_omml_nodes(kids[0]):
                e.append(x)
            sub = etree.SubElement(el, f"{M_PREFIX}sub")
            for x in _mathml_to_omml_nodes(kids[1]):
                sub.append(x)
            return [el]
    if tag in {"msubsup", "munderover"}:
        kids = list(node)
        if len(kids) >= 3:
            el = etree.Element(f"{M_PREFIX}sSubSup")
            e = etree.SubElement(el, f"{M_PREFIX}e")
            for x in _mathml_to_omml_nodes(kids[0]):
                e.append(x)
            sub = etree.SubElement(el, f"{M_PREFIX}sub")
            for x in _mathml_to_omml_nodes(kids[1]):
                sub.append(x)
            sup = etree.SubElement(el, f"{M_PREFIX}sup")
            for x in _mathml_to_omml_nodes(kids[2]):
                sup.append(x)
            return [el]
    if tag == "mfenced":
        d = etree.Element(f"{M_PREFIX}d")
        dpr = etree.SubElement(d, f"{M_PREFIX}dPr")
        bc = etree.SubElement(dpr, f"{M_PREFIX}begChr")
        bc.set(f"{M_PREFIX}val", node.get("open", "("))
        ec = etree.SubElement(dpr, f"{M_PREFIX}endChr")
        ec.set(f"{M_PREFIX}val", node.get("close", ")"))
        e = etree.SubElement(d, f"{M_PREFIX}e")
        for c in node:
            for x in _mathml_to_omml_nodes(c):
                e.append(x)
        return [d]
    if tag == "mtable":
        m_el = etree.Element(f"{M_PREFIX}m")
        for tr in node:
            if _local_tag(tr) == "mtr":
                mr = etree.SubElement(m_el, f"{M_PREFIX}mr")
                for td in tr:
                    e = etree.SubElement(mr, f"{M_PREFIX}e")
                    for c in td:
                        for x in _mathml_to_omml_nodes(c):
                            e.append(x)
        return [m_el]
    out_fb: list[etree._Element] = []
    for c in node:
        out_fb.extend(_mathml_to_omml_nodes(c))
    return out_fb


def latex_to_omml_element(latex: str) -> etree._Element:
    """Convert LaTeX to a native editable Word `<m:oMath>` XML element."""
    omath = etree.Element(f"{M_PREFIX}oMath", nsmap={"m": OMML_NS, "w": W_NS})
    try:
        from latex2mathml.converter import convert as latex_to_mathml

        mml_xml = latex_to_mathml(latex.strip())
        root = etree.fromstring(mml_xml.encode("utf-8"))
        nodes = _mathml_to_omml_nodes(root)
        if nodes:
            for n in nodes:
                omath.append(n)
            return omath
    except Exception:
        pass
    omath.append(_omml_run(latex.strip()))
    return omath


# ── High-DPI Formula & Chart PNG Rendering (for PPTX / PDF / DOCX) ───


def render_latex_png_bytes(latex: str, *, fontsize: int = 16, dpi: int = 240, dark: bool = False) -> bytes | None:
    """Render a LaTeX math expression to crisp PNG bytes using Matplotlib mathtext."""
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        tex = latex.strip()
        if not tex:
            return None
        # Matplotlib mathtext tweaks for common LaTeX aliases
        tex_m = (
            tex.replace(r"\dfrac", r"\frac")
            .replace(r"\tfrac", r"\frac")
            .replace(r"\leqslant", r"\leq")
            .replace(r"\geqslant", r"\geq")
            .replace(r"\text{", r"\mathrm{")
        )
        fg = "#e8eef8" if dark else "#0f172a"
        bg = "#0f1726" if dark else "#ffffff"

        fig = plt.figure(figsize=(8.0, 1.05), dpi=dpi)
        fig.patch.set_facecolor(bg)
        ax = fig.add_axes([0, 0, 1, 1])
        ax.axis("off")
        ax.set_facecolor(bg)
        try:
            ax.text(0.5, 0.5, f"${tex_m}$", fontsize=fontsize, color=fg, ha="center", va="center")
            buf = io.BytesIO()
            fig.savefig(buf, format="png", dpi=dpi, bbox_inches="tight", pad_inches=0.14, facecolor=bg)
            plt.close(fig)
            return buf.getvalue()
        except Exception:
            plt.close(fig)
            # Clean fallback rendering raw formula nicely
            fig2 = plt.figure(figsize=(8.0, 0.85), dpi=dpi)
            fig2.patch.set_facecolor(bg)
            ax2 = fig2.add_axes([0, 0, 1, 1])
            ax2.axis("off")
            ax2.text(0.5, 0.5, tex, fontsize=max(11, fontsize - 3), color=fg, ha="center", va="center", family="monospace")
            buf2 = io.BytesIO()
            fig2.savefig(buf2, format="png", dpi=dpi, bbox_inches="tight", pad_inches=0.14, facecolor=bg)
            plt.close(fig2)
            return buf2.getvalue()
    except Exception:
        return None


def render_verification_chart_png(
    title: str,
    rows: list[dict[str, Any]],
    *,
    dpi: int = 200,
) -> bytes | None:
    """Render a clean horizontal verification bar chart (scores or constraint margins) as PNG bytes."""
    if not rows:
        return None
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt

        # Use SimHei if present for crisp Chinese labels
        plt.rcParams["font.sans-serif"] = ["SimHei", "Microsoft YaHei", "DejaVu Sans"]
        plt.rcParams["axes.unicode_minus"] = False

        labels = [str(r.get("label") or "")[:24] for r in rows[:10]]
        values = [float(r.get("value") or 0.0) for r in rows[:10]]
        colors = [
            "#059669" if r.get("passed", True) else "#e11d48"
            for r in rows[:10]
        ]

        fig, ax = plt.subplots(figsize=(6.8, max(2.6, 0.45 * len(labels) + 1.1)), dpi=dpi)
        y_pos = list(range(len(labels)))
        ax.barh(y_pos, values, color=colors, height=0.58, alpha=0.9)
        ax.set_yticks(y_pos)
        ax.set_yticklabels(labels, fontsize=9.5)
        ax.invert_yaxis()
        ax.axvline(0, color="#64748b", linewidth=0.9, linestyle="--")
        ax.set_title(title[:48], fontsize=11, fontweight="bold", pad=10)
        ax.grid(axis="x", linestyle=":", alpha=0.45)
        for i, v in enumerate(values):
            ax.text(v, i, f" {v:.3g}", va="center", ha="left" if v >= 0 else "right", fontsize=8.5, color="#0f172a")
        fig.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=dpi, facecolor="#ffffff")
        plt.close(fig)
        return buf.getvalue()
    except Exception:
        return None
