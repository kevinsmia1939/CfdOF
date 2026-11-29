# SPDX-License-Identifier: LGPL-3.0-or-later
# SPDX-FileNotice: Part of the CfdOF addon.

import ast
import math
import re


VELOCITY_EXPRESSION_SUBTYPES = ("uniformVelocityInlet", "uniformVelocityOutlet")


def legacySineExpression(average, amplitude, frequency):
    """Represent the saved sine parameters in SI units."""
    return f"{average!r} + {amplitude!r}*sin(2*pi*{frequency!r}*t)"


def compileVelocityExpression(expression):
    """Translate the supported scalar math syntax into an OpenFOAM C++ expression."""
    expression = expression.strip()
    if not expression or len(expression) > 512 or not re.fullmatch(r"[A-Za-z0-9_ .+*/^()\t-]+", expression):
        raise ValueError("Enter a velocity formula such as 2*sin(t).")
    try:
        parsed = ast.parse(expression.replace("^", "**"), mode="eval")
    except SyntaxError as err:
        raise ValueError("Invalid velocity formula. Check operators and parentheses.") from err

    operators = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}
    functions = {"sin", "cos", "tan", "exp", "log", "log10", "sqrt", "abs"}

    def render(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            value = float(node.value)
            if not math.isfinite(value):
                raise ValueError("Velocity formula constants must be finite.")
            return repr(value)
        if isinstance(node, ast.Name):
            if node.id == "t":
                return "t"
            if node.id == "pi":
                return repr(math.pi)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            sign = "-" if isinstance(node.op, ast.USub) else "+"
            return f"({sign}{render(node.operand)})"
        if isinstance(node, ast.BinOp):
            operator = type(node.op)
            if operator in operators:
                return f"({render(node.left)} {operators[operator]} {render(node.right)})"
            if operator is ast.Pow:
                return f"std::pow({render(node.left)}, {render(node.right)})"
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and
                node.func.id in functions and len(node.args) == 1 and not node.keywords):
            return f"std::{node.func.id}({render(node.args[0])})"
        raise ValueError("Use numbers, t, pi, arithmetic, and sin, cos, tan, exp, log, log10, sqrt or abs.")

    return render(parsed.body)
