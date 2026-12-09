"""Reference parser: ``.qmScript`` text + variable values -> shot dict (see shot.py).

Chimera's C++ QM window does the real parsing with its own ScriptStream / Expression / parameter
system; this module defines the language and is used for tests and for running scripts from Python.

Syntax (case-insensitive; times in ms, amplitudes/voltages in V, frequencies in MHz)::

    % comment to end of line          /* block comment */
    var name value                    local constant
    t += expr      t++      t = expr  advance / set the time cursor
    amp: ch v                         RF amplitude (0 = tone fully off)
    ampramp: ch a b dur               RF amplitude ramp (rf_sticky channels)
    freq: ch f                        RF frequency
    freqramp: ch f1 f2 dur            linear frequency ramp (rf channels)
    dac: ch v                         DC level (volts at the device)
    dacramp: ch a b dur               DC ramp
    on: ch / off: ch                  digital output
    pulseon: ch len                   digital on at t, off at t + len

Expressions may use numbers, variables, + - * / ** ( ) and sin cos exp ln log10 int. Tokens are
separated by whitespace; parentheses group a multi-token expression, e.g. ``t += (44 - blueshellback)``.
"""

from __future__ import annotations

import ast
import math
import re
from collections.abc import Mapping, Sequence
from typing import Any

_FUNCS = {"sin": math.sin, "cos": math.cos, "exp": math.exp, "ln": math.log, "log10": math.log10, "int": int}
_CMD_ARGS = {
    "on:": 1,
    "off:": 1,
    "amp:": 2,
    "ampramp:": 4,
    "freq:": 2,
    "freqramp:": 4,
    "dac:": 2,
    "dacramp:": 4,
    "pulseon:": 2,
}


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", lambda m: "\n" * m.group(0).count("\n"), text, flags=re.S)
    return "\n".join(line.split("%", 1)[0] for line in text.splitlines())


def _tokenize(text: str) -> list[tuple[str, int]]:
    """Whitespace tokens, joining tokens until parentheses balance (like Chimera's ScriptStream)."""
    out: list[tuple[str, int]] = []
    buf, depth, start_line = "", 0, 0
    for lineno, line in enumerate(_strip_comments(text).lower().splitlines(), start=1):
        for tok in line.split():
            if not buf:
                start_line = lineno
            buf = f"{buf} {tok}" if buf else tok
            depth += tok.count("(") - tok.count(")")
            if depth <= 0:
                out.append((buf, start_line))
                buf, depth = "", 0
    if buf:
        raise ValueError(f"line {start_line}: unbalanced parentheses in {buf!r}")
    # Split forms like "t+=5" / "t+=" into separate tokens.
    split: list[tuple[str, int]] = []
    for tok, ln in out:
        m = re.fullmatch(r"t(\+\+|\+=|=)(.*)", tok)
        if m and tok != "t":
            split.append(("t", ln))
            split.append((m.group(1), ln))
            if m.group(2):
                split.append((m.group(2), ln))
        else:
            split.append((tok, ln))
    return split


class _Expr:
    """Compiled expression with its free variable names."""

    def __init__(self, text: str, line: int):
        self.text = text
        try:
            self.tree = ast.parse(text.replace("^", "**"), mode="eval")
        except SyntaxError as e:
            raise ValueError(f"line {line}: bad expression {text!r}") from e
        self.names = sorted(
            {n.id for n in ast.walk(self.tree) if isinstance(n, ast.Name) and n.id not in _FUNCS}
        )
        for node in ast.walk(self.tree):
            if not isinstance(
                node,
                (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Call, ast.Load,
                 ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.USub, ast.UAdd),
            ):
                raise ValueError(f"line {line}: unsupported syntax in expression {text!r}")

    def eval(self, env: Mapping[str, float]) -> float:
        return float(_eval_node(self.tree.body, env))


def _eval_node(node: ast.AST, env: Mapping[str, float]) -> float:
    if isinstance(node, ast.Constant):
        return float(node.value)
    if isinstance(node, ast.Name):
        if node.id not in env:
            raise KeyError(node.id)
        return env[node.id]
    if isinstance(node, ast.UnaryOp):
        v = _eval_node(node.operand, env)
        return -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BinOp):
        a, b = _eval_node(node.left, env), _eval_node(node.right, env)
        if isinstance(node.op, ast.Add):
            return a + b
        if isinstance(node.op, ast.Sub):
            return a - b
        if isinstance(node.op, ast.Mult):
            return a * b
        if isinstance(node.op, ast.Div):
            return a / b
        return a**b
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _FUNCS:
        return float(_FUNCS[node.func.id](*[_eval_node(a, env) for a in node.args]))
    raise ValueError("unsupported expression")


def parse_qmscript(
    text: str,
    variables: Mapping[str, float | Sequence[float]] | None = None,
    *,
    reps: int = 1,
) -> dict[str, Any]:
    """Parse ``text`` into a shot dict. ``variables`` maps name -> value or list (one per variation)."""
    variables = {k.lower(): v for k, v in (variables or {}).items()}
    n_var = 1
    for k, v in variables.items():
        if isinstance(v, (list, tuple)):
            if n_var not in (1, len(v)) and len(v) != 1:
                raise ValueError(f"variable {k}: {len(v)} values, other variables have {n_var}")
            n_var = max(n_var, len(v))
    per_var: dict[str, list[float]] = {}
    for k, v in variables.items():
        vals = list(v) if isinstance(v, (list, tuple)) else [float(v)]
        per_var[k] = [float(x) for x in (vals * n_var if len(vals) == 1 else vals)]

    local: dict[str, float] = {}
    exprs: list[str] = []
    expr_index: dict[str, int] = {}
    columns: list[list[float]] = []  # one column (all variations) per expr

    def ref(text_: str, line: int) -> tuple[float, int | None]:
        """Return (constant, None) or (0, expr index)."""
        e = _Expr(text_, line)
        free = [n for n in e.names if n not in local]
        if not free:
            return e.eval(local), None
        missing = [n for n in free if n not in per_var]
        if missing:
            raise ValueError(f"line {line}: unknown variable(s) {', '.join(missing)} in {text_!r}")
        key = e.text
        if key not in expr_index:
            col = [e.eval({**local, **{n: per_var[n][i] for n in free}}) for i in range(n_var)]
            if all(c == col[0] for c in col) and not any(len(set(per_var[n])) > 1 for n in free):
                return col[0], None  # variables that do not vary fold to constants
            expr_index[key] = len(exprs)
            exprs.append(key)
            columns.append(col)
        return 0.0, expr_index[key]

    def value(text_: str, line: int) -> Any:
        c, x = ref(text_, line)
        return c if x is None else {"x": x}

    t_ms = 0.0
    t_x: list[int] = []
    commands: list[dict[str, Any]] = []
    toks = _tokenize(text)
    i = 0

    def take(n: int, line: int) -> list[str]:
        nonlocal i
        if i + n > len(toks):
            raise ValueError(f"line {line}: command needs {n} argument(s)")
        args = [toks[i + k][0] for k in range(n)]
        i += n
        return args

    while i < len(toks):
        tok, line = toks[i]
        i += 1
        if tok == "t":
            (op,) = take(1, line)
            if op == "++":
                t_ms += 1.0
            elif op in {"+=", "="}:
                (arg,) = take(1, line)
                c, x = ref(arg, line)
                if op == "=":
                    t_ms, t_x = 0.0, []
                t_ms += c
                if x is not None:
                    t_x.append(x)
            else:
                raise ValueError(f"line {line}: expected 't += expr', 't++' or 't = expr'")
        elif tok == "var":
            name, val = take(2, line)
            c, x = ref(val, line)
            if x is not None:
                raise ValueError(f"line {line}: 'var {name}' must be a constant")
            local[name] = c
        elif tok in _CMD_ARGS:
            args = take(_CMD_ARGS[tok], line)
            ch = args[0]
            t = {"ms": t_ms, "x": list(t_x)}
            op = tok[:-1]
            if op == "pulseon":
                c, x = ref(args[1], line)
                commands.append({"op": "on", "ch": ch, "t": t, "line": line})
                commands.append(
                    {"op": "off", "ch": ch, "t": {"ms": t_ms + c, "x": list(t_x) + ([x] if x is not None else [])},
                     "line": line}
                )
                continue
            cmd: dict[str, Any] = {"op": op, "ch": ch, "t": t, "line": line}
            if op in {"amp", "dac"}:
                cmd["v"] = value(args[1], line)
            elif op == "freq":
                cmd["f"] = value(args[1], line)
            elif op in {"ampramp", "dacramp", "freqramp"}:
                cmd["a"] = value(args[1], line)
                cmd["b"] = value(args[2], line)
                c, x = ref(args[3], line)
                cmd["dur"] = {"ms": c, "x": [x] if x is not None else []}
            commands.append(cmd)
        else:
            raise ValueError(f"line {line}: unrecognized QM script command {tok!r}")

    variations = [[columns[j][v] for j in range(len(exprs))] for v in range(n_var)]
    return {
        "exprs": exprs,
        "variations": variations,
        "reps": reps,
        "commands": commands,
        "end": {"ms": t_ms, "x": t_x},
    }
