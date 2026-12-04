"""Parser and evaluator for MarketData Desk's offline Pine v6 subset."""

import ast
import hashlib
import operator
import re
from dataclasses import dataclass
from math import floor, isfinite

from backtest import BacktestError, PlotData, PlotStyle, ScriptIdentity, Setup, Signal


PRICES = ("open", "high", "low", "close", "volume")
INPUTS = ("input", "input.int", "input.float", "input.bool", "input.source")
TA = ("ta.ema", "ta.rsi", "ta.crossover", "ta.crossunder")
ARITHMETIC = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
              ast.Mod: operator.mod}
COMPARISONS = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Gt: operator.gt, ast.GtE: operator.ge,
               ast.Lt: operator.lt, ast.LtE: operator.le}
LEX = re.compile(r'''"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|//.*|:=|<<=|[#;:]''')
NUMBER = ("int", "float")
PERSISTENT = "__pine_var_"
PLOT_COLORS = dict(zip(
    "aqua black blue fuchsia gray green lime maroon navy olive orange purple red silver teal white yellow".split(),
    "#00bcd4 #363a45 #2196f3 #e040fb #787b86 #4caf50 #00e676 #880e4f #311b92 #808000 #ff9800 "
    "#9c27b0 #f23645 #b2b5be #089981 #ffffff #fdd835".split()))


class PineError(BacktestError):
    def __init__(self, line, message):
        self.line = line
        super().__init__(f"Line {line}: {message}")


def fail(node, message):
    raise PineError(node.lineno, message)


def name_of(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        return f"{node.value.id}.{node.attr}"
    return ""


def args(call, fields, positional, required=()):
    if len(call.args) > positional:
        fail(call, f"{name_of(call.func)} accepts at most {positional} positional arguments here.")
    bound = dict(zip(fields, call.args))
    for arg in call.keywords:
        if arg.arg not in fields or arg.arg in bound:
            fail(arg, f"Unsupported or repeated argument '{arg.arg or '**'}'.")
        bound[arg.arg] = arg.value
    for key in required:
        if key not in bound:
            fail(call, f"Missing argument '{key}'.")
    return bound


def literal(node):
    if isinstance(node, ast.Constant) and type(node.value) in (int, float, str):
        if type(node.value) is str or abs(node.value) <= 1e12:
            return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        value = literal(node.operand)
        if type(value) in (int, float):
            return value if isinstance(node.op, ast.UAdd) else -value
    if isinstance(node, ast.Name) and node.id in ("true", "false"):
        return node.id == "true"
    fail(node, "Expected a Pine literal within the supported range.")


def text_literal(node):
    value = literal(node)
    if not isinstance(value, str) or not value.strip() or len(value) > 160 or not value.isprintable():
        fail(node, "Use a printable quoted name of 1 to 160 characters.")
    return value


def compare(operation, left, right):
    if left is None or right is None:
        return False
    if isinstance(left, float) or isinstance(right, float):
        left, right = round(left, 9), round(right, 9)
    return operation(left, right)


@dataclass(frozen=True)
class Order:
    line: int
    id: str
    side: int
    stop: ast.expr
    target: ast.expr
    relative_ticks: bool


@dataclass(frozen=True)
class Write:
    name: str
    value: ast.expr


@dataclass(frozen=True)
class Studies:
    nodes: tuple


@dataclass(frozen=True)
class Block:
    statements: tuple
    locals: tuple[str, ...]


@dataclass(frozen=True)
class Branch:
    condition: ast.expr
    yes: Block
    no: Block


@dataclass(frozen=True)
class Program:
    identity: ScriptIdentity
    orders: Block
    studies: dict
    inputs: dict
    initial_values: dict
    indicator: bool
    styles: tuple[PlotStyle, ...]

    def runtime(self, tick):
        return Runtime(self, tick)

    def indicator_plots(self, dataset, start, end, tick):
        runtime = self.runtime(tick)
        plots = PlotData(self.styles, {})
        for bar in dataset.candles:
            day = bar.ist.date()
            if day > end:
                break
            runtime.on_close(bar, 0, allow_orders=False, shorts=False)
            if day >= start:
                plots.rows[bar.stamp] = tuple(runtime.plotted)
        return plots


class Compiler:
    def __init__(self, indicator, overlay):
        self.types = dict.fromkeys((*PRICES, "strategy.position_size", "syminfo.mintick"), "float")
        self.types.update(bar_index="int", true="bool", false="bool", na="na")
        self.types["barstate.isconfirmed"] = "bool"
        self.constants = {}
        self.studies = {}
        self.pending_studies = []
        self.inputs = {}
        self.input_labels = []
        self.ids = set()
        self.initial_values = {}
        self.locals = set()
        self.in_orders = False
        self.indicator = indicator
        self.overlay = overlay
        self.styles = []
        self.lower_series = {"volume", "bar_index", "strategy.position_size"}

    def expression(self, node, *, input_allowed=False):
        if isinstance(node, ast.Constant):
            return type(literal(node)).__name__
        reference = name_of(node)
        if self.indicator and reference == "strategy.position_size":
            fail(node, "Position size is available only in a strategy.")
        if reference in self.types:
            return self.types[reference]
        if isinstance(node, ast.UnaryOp):
            kind = self.expression(node.operand)
            if isinstance(node.op, ast.Not) and kind == "bool":
                return "bool"
            if isinstance(node.op, (ast.UAdd, ast.USub)) and kind in NUMBER:
                return kind
        if isinstance(node, ast.BinOp) and type(node.op) in ARITHMETIC:
            a, b = self.expression(node.left), self.expression(node.right)
            if a in NUMBER and b in NUMBER:
                return "float" if "float" in (a, b) or isinstance(node.op, ast.Div) else "int"
        if isinstance(node, ast.BoolOp):
            if all(self.expression(value) == "bool" for value in node.values):
                return "bool"
        if isinstance(node, ast.Compare) and len(node.ops) == 1 and type(node.ops[0]) in COMPARISONS:
            a, b = self.expression(node.left), self.expression(node.comparators[0])
            if (a in NUMBER and b in NUMBER) or (a == b == "bool" and isinstance(node.ops[0], (ast.Eq, ast.NotEq))):
                return "bool"
        if isinstance(node, ast.Call):
            function = name_of(node.func)
            if function in INPUTS and input_allowed:
                return self.input_value(node, function)
            if function in TA:
                return self.study(node, function)
            if function in ("int", "math.round") and len(node.args) == 1 and not node.keywords:
                if self.expression(node.args[0]) not in NUMBER:
                    fail(node, f"{function} requires a numeric expression.")
                return "int"
            if function == "na" and len(node.args) == 1 and not node.keywords:
                self.expression(node.args[0])
                return "bool"
            fail(node, f"Unsupported function or placement '{function or ast.unparse(node.func)}'.")
        if isinstance(node, (ast.Name, ast.Attribute)):
            fail(node, f"Unknown or unsupported series '{reference or ast.unparse(node)}'.")
        fail(node, "Unsupported expression or incompatible types.")

    def input_value(self, node, function):
        numeric = function in ("input.int", "input.float")
        fields = ("defval", "title", "minval", "maxval", "step") if numeric else ("defval", "title")
        params = args(node, fields, 2, ("defval",))
        default = params["defval"]
        label = text_literal(params["title"]) if "title" in params else ""
        if function == "input.source":
            value = name_of(default)
            if value not in PRICES:
                fail(default, "input.source requires open, high, low, close, or volume as its default.")
            kind = "float"
        else:
            value = literal(default)
            kind = type(value).__name__
            wanted = function.split(".")[-1]
            if (wanted == "int" and kind != "int" or wanted == "float" and kind not in NUMBER
                    or wanted == "bool" and kind != "bool" or wanted == "input" and kind not in (*NUMBER, "bool")):
                fail(default, f"Invalid default for {function}.")
            for key, predicate in (("minval", lambda n: n <= value), ("maxval", lambda n: n >= value),
                                   ("step", lambda n: n > 0)):
                if key in params:
                    limit = literal(params[key])
                    allowed = (int,) if wanted == "int" else (int, float)
                    if type(limit) not in allowed or not predicate(limit):
                        fail(params[key], f"Invalid {key} for {function}.")
            if wanted == "float":
                kind, value = "float", float(value)
        self.inputs[node] = (function == "input.source", value, label)
        return kind

    def study(self, node, function):
        if self.in_orders and any(name_of(part) in self.locals or name_of(part) in self.initial_values
                                  for part in ast.walk(node) if isinstance(part, ast.Name)):
            fail(node, "Declare indicators using local or mutable values at the top level before trading conditions.")
        if function in ("ta.ema", "ta.rsi"):
            fields = ("source", "length")
            p = args(node, fields, 2, fields)
            source, length = p["source"], p["length"]
            if self.expression(source) not in NUMBER:
                fail(source, "The indicator source must be numeric.")
            size = self.constants.get(name_of(length)) if isinstance(length, ast.Name) else literal(length)
            if type(size) is not int or not 1 <= size <= 5000:
                fail(length, "Use a fixed integer or input.int length from 1 to 5,000.")
            self.studies[node] = function, source, size
            kind = "float"
        else:
            fields = ("source1", "source2")
            p = args(node, fields, 2, fields)
            a, b = p["source1"], p["source2"]
            if self.expression(a) not in NUMBER or self.expression(b) not in NUMBER:
                fail(node, "Crossovers require two numeric series.")
            self.studies[node] = function, a, b
            kind = "bool"
        self.pending_studies.append(node)
        return kind

    def assignment(self, statement, *, local=False):
        if isinstance(statement, ast.Assign):
            target = statement.targets[0] if len(statement.targets) == 1 else None
        else:
            target = statement.target
        if (not isinstance(target, ast.Name) or not re.fullmatch(r"[A-Za-z_]\w*", target.id, re.ASCII)
                or target.id in self.types or target.id.startswith(PERSISTENT)
                or target.id in ("strategy", "ta", "input", "syminfo", "barstate", "math", "int", "float", "bool")):
            fail(statement, "Declare a new variable once in its scope.")
        value = statement.value
        if value is None:
            fail(statement, "A declaration needs an initial value.")
        kind = self.expression(value, input_allowed=not local)
        persistent = False
        if isinstance(statement, ast.AnnAssign):
            annotation = name_of(statement.annotation)
            persistent = annotation.startswith(PERSISTENT)
            if persistent:
                if local:
                    fail(statement, "Declare persistent var values at the top level.")
                annotation = annotation.removeprefix(PERSISTENT)
            if annotation != kind and not (annotation == "float" and kind == "int"):
                fail(statement, "The declared type does not match the expression.")
            kind = annotation
        if kind not in (*NUMBER, "bool"):
            fail(statement, "Variables must hold a number, Boolean, or price series.")
        self.types[target.id] = kind
        if persistent:
            self.initial_values[target.id] = literal(value)
            return None
        if local:
            self.locals.add(target.id)
            return Write(target.id, value)
        if self.lower_scale(value):
            self.lower_series.add(target.id)
        if value in self.inputs:
            series, default, title = self.inputs[value]
            display = str(default).lower() if type(default) is bool else str(default)
            self.input_labels.append(f"{title or target.id} = {display}")
            if not series and kind == "int":
                self.constants[target.id] = default
        elif kind == "int":
            if isinstance(value, ast.Constant):
                self.constants[target.id] = value.value
            elif name_of(value) in self.constants:
                self.constants[target.id] = self.constants[name_of(value)]
        return Write(target.id, value)

    def lower_scale(self, expression):
        return any(name_of(part) in self.lower_series or name_of(part) == "ta.rsi" for part in ast.walk(expression))

    def block(self, statements, *, local=False):
        inherited_types, inherited_locals = self.types, self.locals
        self.types, self.locals = self.types.copy(), self.locals.copy()
        ordered = []
        declared = []
        entries = {}
        for statement in statements:
            start = len(ordered)
            node = statement.value if isinstance(statement, ast.Expr) else None
            function = name_of(node.func) if isinstance(node, ast.Call) else ""
            self.in_orders = local or (function != "plot" and not isinstance(statement, (ast.Assign, ast.AnnAssign)))
            if isinstance(statement, ast.If):
                if self.expression(statement.test) != "bool":
                    fail(statement, "An if condition must be Boolean.")
                ordered.append(Branch(statement.test, self.block(statement.body, local=True),
                                      self.block(statement.orelse, local=True)))
            elif isinstance(statement, ast.AugAssign) and isinstance(statement.op, ast.LShift):
                name = name_of(statement.target)
                if name not in self.initial_values:
                    fail(statement, ":= can update only a declared top-level var in this editor.")
                kind = self.expression(statement.value)
                target = self.types[name]
                if kind != target and not (target == "float" and kind == "int"):
                    fail(statement, ":= value must match the variable's declared type.")
                if self.lower_scale(statement.value):
                    self.lower_series.add(name)
                ordered.append(Write(name, statement.value))
            elif isinstance(statement, (ast.Assign, ast.AnnAssign)):
                write = self.assignment(statement, local=local)
                if write:
                    if local:
                        declared.append(write.name)
                    ordered.append(write)
            elif not isinstance(node, ast.Call):
                fail(statement, "Use indented if blocks, supported declarations, assignments, or paired trading orders.")
            elif function == "strategy.entry":
                if self.indicator:
                    fail(node, "Indicator-only scripts cannot place orders. Use strategy() for trading rules.")
                fields = ("id", "direction")
                p = args(node, fields, 2, fields)
                id_, direction = text_literal(p["id"]), name_of(p["direction"])
                if id_ in self.ids or direction not in ("strategy.long", "strategy.short"):
                    fail(node, "Use a unique literal entry ID and strategy.long or strategy.short.")
                self.ids.add(id_)
                entries[id_] = (node.lineno, 1 if direction == "strategy.long" else -1)
            elif function == "strategy.exit":
                fields = ("id", "from_entry", "stop", "limit", "loss", "profit")
                p = args(node, fields, 2, fields[:2])
                text_literal(p["id"])
                id_ = text_literal(p["from_entry"])
                if id_ not in entries:
                    fail(node, "Pair one exit with an earlier entry in the same block. Dynamic exit updates are unsupported.")
                bracket = set(p).difference(fields[:2])
                if bracket not in ({"stop", "limit"}, {"loss", "profit"}):
                    fail(node, "Use either stop and limit prices or loss and profit tick distances.")
                relative = "loss" in bracket
                stop, target = (p["loss"], p["profit"]) if relative else (p["stop"], p["limit"])
                for expression in (stop, target):
                    if self.expression(expression) not in NUMBER:
                        fail(expression, "Both exit levels must be numeric.")
                line, side = entries.pop(id_)
                ordered.append(Order(line, id_, side, stop, target, relative))
            elif function == "plot" and not local:
                p = args(node, ("series", "title", "color", "linewidth"), 4, ("series",))
                if self.expression(p["series"]) not in NUMBER:
                    fail(p["series"], "plot() needs a numeric series.")
                series = p["series"]
                title = text_literal(p["title"]) if "title" in p else ast.unparse(series)
                color = name_of(p["color"]) if "color" in p else "color.blue"
                if not color.startswith("color.") or color[6:] not in PLOT_COLORS:
                    fail(p["color"], "Use a supported built-in chart color.")
                width = 1
                if "linewidth" in p:
                    width = literal(p["linewidth"])
                    if type(width) is not int or width <= 0:
                        fail(p["linewidth"], "Plot line width must be a positive integer.")
                pane = "indicator" if self.lower_scale(series) or not self.overlay else "price"
                self.styles.append(PlotStyle(title, PLOT_COLORS[color[6:]], width, pane))
                ordered.append(series)  # Top-level numeric expressions record a plot in source order.
            else:
                fail(node, f"Unsupported statement '{function or ast.unparse(node.func)}'.")
            if not local and self.pending_studies:
                # Advance studies inside branches on every bar, before evaluating the branch.
                ordered[start:start] = [Studies(tuple(self.pending_studies))]
                self.pending_studies.clear()
        if entries:
            line, _ = next(iter(entries.values()))
            raise PineError(line, "This entry needs a paired strategy.exit in the same block.")
        self.types, self.locals = inherited_types, inherited_locals
        return Block(tuple(ordered), tuple(declared))


def compile_script(source, origin="Pasted script"):
    encoded = source.encode("utf-8")
    if len(encoded) > 65_536 or len(source.splitlines()) > 500:
        raise PineError(1, "This editor supports scripts up to 500 lines and 64 KiB of text.")
    lines = []
    version_line = None
    for i, raw in enumerate(source.splitlines(), 1):
        stripped = raw.strip()
        if stripped.startswith("//@version"):
            if version_line is not None or not re.fullmatch(r"//@version\s*=\s*6", stripped):
                raise PineError(i, "Use a single //@version=6 directive.")
            version_line = i
        update = False
        for token in LEX.finditer(raw):
            if token[0].startswith("//"):
                raw = raw[:token.start()]
                break
            if token[0] == ":=":
                update = True
            if token[0] in ("#", ";", ":", "<<="):
                raise PineError(i, "Use Pine // comments, simple = declarations, and indented blocks.")
        line = raw.rstrip()
        if update:
            line, count = re.subn(r"^(\s*[A-Za-z_]\w*)\s*:=", r"\1 <<=", line)
            if not count:
                raise PineError(i, ":= must update a named variable in its own statement.")
        if re.match(r"^\s*else\s+if\s+", line):
            line = re.sub(r"^(\s*)else\s+if\s+", r"\1elif ", line) + ":"
        elif re.match(r"^\s*if\s+", line) or line.strip() == "else":
            line += ":"
        line = re.sub(r"^(\s*)var\s+(int|float|bool)\s+([A-Za-z_]\w*)\s*=\s*", rf"\1\3: {PERSISTENT}\2 = ", line)
        line = re.sub(r"^(\s*)(int|float|bool)\s+([A-Za-z_]\w*)\s*=\s*", r"\1\3: \2 = ", line)
        lines.append(line)
    if version_line is None:
        raise PineError(1, "Add //@version=6 before the strategy declaration.")
    try:
        tree = ast.parse("\n".join(lines))
    except SyntaxError as error:
        raise PineError(error.lineno or 1, "Invalid or unsupported Pine syntax. Use indented if blocks and simple declarations.") from None
    except RecursionError:
        raise PineError(1, "This script is too deeply nested for the local Pine subset.") from None
    if sum(1 for _ in ast.walk(tree)) > 2500:
        raise PineError(1, "This script is too complex for the local Pine subset.")
    pending = [(tree, 0)]
    while pending:
        node, depth = pending.pop()
        if depth > 40:
            raise PineError(getattr(node, "lineno", 1), "This statement is too deeply nested.")
        pending.extend((child, depth + 1) for child in ast.iter_child_nodes(node))
    if not tree.body:
        raise PineError(version_line, "Add a strategy() declaration and trading orders.")
    first, *body = tree.body
    if (first.lineno <= version_line or not isinstance(first, ast.Expr) or not isinstance(first.value, ast.Call)
            or name_of(first.value.func) not in ("strategy", "indicator")):
        fail(first, "Start with strategy() or indicator() after //@version=6.")
    indicator = name_of(first.value.func) == "indicator"
    fields = ("title", "overlay") if indicator else ("title", "overlay", "pyramiding", "process_orders_on_close")
    p = args(first.value, fields, 1, ("title",))
    title = text_literal(p["title"])
    if "overlay" in p and type(literal(p["overlay"])) is not bool:
        fail(p["overlay"], "overlay must be true or false.")
    if "pyramiding" in p:
        pyramiding = literal(p["pyramiding"])
        if type(pyramiding) is not int or pyramiding != 0:
            fail(p["pyramiding"], "Only pyramiding=0 is supported.")
    close_orders = literal(p["process_orders_on_close"]) if "process_orders_on_close" in p else None
    if close_orders is not None and type(close_orders) is not bool:
        fail(p["process_orders_on_close"], "process_orders_on_close must be true or false.")
    compiler = Compiler(indicator, literal(p["overlay"]) if "overlay" in p else False)
    orders = compiler.block(body)
    if indicator and not compiler.styles:
        fail(first, "An indicator needs at least one numeric plot().")
    if not indicator and not compiler.ids and not compiler.styles:
        fail(first, "Add a numeric plot() or paired entry and exit rules.")
    identity = ScriptIdentity(title, origin, hashlib.sha256(encoded).hexdigest(), tuple(compiler.input_labels), close_orders)
    return Program(identity, orders, compiler.studies, compiler.inputs, compiler.initial_values,
                   not compiler.ids, tuple(compiler.styles))


class Runtime:
    def __init__(self, program, tick):
        self.program = program
        self.values = {"syminfo.mintick": tick, "true": True, "false": False, "na": None,
                       "barstate.isconfirmed": True, **program.initial_values}
        self.state = {}
        self.cache = {}
        self.index = -1
        self.plotted = []

    def evaluate(self, node):
        if node in self.cache:
            return self.cache[node]
        ref = name_of(node)
        if ref in self.values:
            return self.values[ref]
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.UnaryOp):
            value = self.evaluate(node.operand)
            return not value if isinstance(node.op, ast.Not) else None if value is None else (
                value if isinstance(node.op, ast.UAdd) else -value)
        if isinstance(node, ast.BoolOp):
            values = (self.evaluate(value) for value in node.values)
            return all(values) if isinstance(node.op, ast.And) else any(values)
        if isinstance(node, ast.BinOp):
            left, right = self.evaluate(node.left), self.evaluate(node.right)
            if left is None or right is None:
                return None
            try:
                value = ARITHMETIC[type(node.op)](float(left), float(right))
            except (OverflowError, ZeroDivisionError):
                return None
            return value if isfinite(value) else None
        if isinstance(node, ast.Compare):
            left, right = self.evaluate(node.left), self.evaluate(node.comparators[0])
            return compare(COMPARISONS[type(node.ops[0])], left, right)
        if node in self.program.inputs:
            series, value, _ = self.program.inputs[node]
            return self.values[value] if series else value
        if isinstance(node, ast.Call):
            function = name_of(node.func)
            value = self.evaluate(node.args[0])
            if function == "na":
                return value is None
            if value is None:
                return None
            if function == "int":
                return int(value)
            if function == "math.round":
                down = floor(value)
                return down + (value - down >= 0.5)
        fail(node, "This expression could not be evaluated.")

    def update_study(self, node):
        function, source, param = self.program.studies[node]
        current = self.evaluate(source)
        prior = self.state.get(node)
        if function == "ta.ema":
            if current is not None:
                prior = current if prior is None else prior + (current - prior) * 2 / (param + 1)
                self.state[node] = prior
            result = prior
        elif function == "ta.rsi":
            previous, gain, loss, count = prior or (None, 0.0, 0.0, 0)
            if current is not None:
                if previous is not None:
                    delta = current - previous
                    up, down = max(delta, 0), max(-delta, 0)
                    if count < param:
                        gain, loss, count = gain + up / param, loss + down / param, count + 1
                    else:
                        gain, loss = gain + (up - gain) / param, loss + (down - loss) / param
                self.state[node] = current, gain, loss, count
            result = (100 if loss == 0 else 100 - 100 / (1 + gain / loss)) if count == param else None
        else:
            other = self.evaluate(param)
            result = False
            if prior is not None and current is not None and other is not None:
                a, b = prior
                before, now = (operator.le, operator.gt) if function == "ta.crossover" else (operator.ge, operator.lt)
                result = compare(before, a, b) and compare(now, current, other)
            self.state[node] = (current, other) if current is not None and other is not None else None
        self.cache[node] = result

    def execute(self, block, orders):
        for item in block.statements:
            if isinstance(item, Branch):
                self.execute(item.yes if self.evaluate(item.condition) else item.no, orders)
            elif isinstance(item, Write):
                self.values[item.name] = self.evaluate(item.value)
            elif isinstance(item, Studies):
                for node in item.nodes:
                    self.update_study(node)
            elif isinstance(item, ast.expr):
                self.plotted.append(self.evaluate(item))
            elif orders is not None:
                orders.append((item, self.evaluate(item.stop), self.evaluate(item.target)))
        for name in block.locals:
            self.values.pop(name)

    def on_close(self, bar, position_size, *, allow_orders, shorts):
        self.index += 1
        try:
            volume = float(bar.volume)
            if not isfinite(volume):
                volume = None
        except (TypeError, ValueError):
            volume = None
        self.values.update(open=bar.open, high=bar.high, low=bar.low, close=bar.close, volume=volume, bar_index=self.index)
        self.values["strategy.position_size"] = position_size
        self.cache.clear()
        self.plotted.clear()
        orders = [] if allow_orders else None
        self.execute(self.program.orders, orders)
        reason = ""
        if orders:
            for order, stop, target in sorted(orders, key=lambda item: item[0].line):
                if order.side < 0 and not shorts:
                    reason = f"Line {order.line}: {order.id} skipped because Backtest direction is Long only."
                    continue
                if stop is None or target is None or not (isfinite(stop) and isfinite(target)):
                    return None, f"Line {order.line}: {order.id} skipped because the stop or target was unavailable."
                if order.relative_ticks and not all(value > 0 and value == int(value) for value in (stop, target)):
                    return None, f"Line {order.line}: {order.id} skipped because loss and profit need positive whole ticks."
                return Signal(Setup(order.side, bar.stamp), bar, stop, target, order.relative_ticks), ""
        return None, reason
