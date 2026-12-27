"""Schreibt bedarf.json: welche Klassen, Felder, Funktionen, Tabellen und Spalten des Spiels jeder Schalter braucht.

Nur fuer die Entwicklung, bei laufendem Spiel und nach jeder Aenderung am Trainer:  python bedarf.py
Die Liste entsteht aus dem Quelltext. Er wird dafuer grob durchgespielt: Was koennen die Zeichenketten sein, die bei ue.off, inv.call,
g.table ... ankommen? Welche Klasse das Objekt davor hat, weiss die Reflection des Spiels. Ob ein neues Spiel alles noch hat, prueft
diagnose.py. Hier wird das Spiel nur gelesen.
"""
import ast
import itertools
import json
import pathlib
import re
import sys

import diagnose
from layout import KNOWN

HERE = pathlib.Path(__file__).parent
SKIP = {"bedarf", "diagnose", "layout", "ue_reader", "invoker", "widgets", "windows", "paths", "starter", "lang"}  # der Kern prueft sich selbst, widgets kennt das Spiel nicht
SEEDS = {"pc": "PalPlayerController", "pawn": "PalPlayerCharacter", "state": "PalPlayerState"}  # so faengt Player an
HANDLES = {"g": "Game", "game": "Game", "p": "Player", "player": "Player"}  # so heissen sie ueberall im Trainer
MANY = 600
USES = {"spot": "transform", "text": "text", "label": "text", "table": "row_map", "enum": "enum_names", "_enum": "enum_names", "default": "default_object",
        "ZeroAfterTick": "tick_component"}  # diese Funktionen brauchen einen Wert aus layout.py


class Any: pass            # irgendetwas Unbekanntes
class Seq:
    def __init__(self, parts): self.parts = parts          # Liste von Moeglichkeiten je Element
class Map:
    def __init__(self, keys, values): self.keys, self.values = keys, values
class Fun:
    def __init__(self, node, env, cls, module): self.node, self.env, self.cls, self.module = node, env, cls, module
class Obj:
    def __init__(self, kind): self.kind = kind             # Objekt des Spiels
class Addr:
    def __init__(self, field, kind=None): self.field, self.kind = field, kind  # Adresse eines Felds, kind = Klasse der Elemente einer Liste
class Mask:
    def __init__(self, pattern): self.pattern = pattern    # Text mit unbekannten Stellen


def show(values):
    """Vergleichbare Kurzform, damit nichts zweimal durchgespielt wird."""
    return tuple(sorted({repr(v) if isinstance(v, (str, int, float, bytes)) else type(v).__name__ + str(getattr(v, "kind", "") or getattr(v, "pattern", "")
                         or id(getattr(v, "node", None)) * isinstance(v, Fun) or [show(x) for x in getattr(v, "parts", ())] or id(v) * isinstance(v, Map))
                         for v in values}))[:60]


class Source:
    """Alle Module, Klassen und Funktionen des Trainers."""

    def __init__(self):
        self.trees = {f.stem: ast.parse(f.read_text(encoding="utf-8")) for f in sorted(HERE.glob("*.py")) if f.stem not in SKIP}
        self.top, self.classes = {}, {}
        for module, tree in self.trees.items():
            names = self.top[module] = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module in self.trees:
                    names.update({a.asname or a.name: ("from", node.module, a.name) for a in node.names})
                elif isinstance(node, ast.Import):
                    names.update({a.asname or a.name: ("module", a.name) for a in node.names if a.name in self.trees})
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                    names[node.name] = node
                    if isinstance(node, ast.ClassDef):
                        self.classes[node.name] = module, node
                elif isinstance(node, ast.Assign):
                    for target in node.targets:
                        pairs = zip(target.elts, node.value.elts) if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple) else [(target, node.value)]
                        names.update({t.id: ("value", v) for t, v in pairs if isinstance(t, ast.Name)})

    def line(self, name):
        """Klasse und ihre Basisklassen."""
        out, todo = [], [name]
        while todo:
            name = todo.pop(0)
            if name in self.classes and name not in out:
                out.append(name)
                todo += [b.id if isinstance(b, ast.Name) else getattr(b, "attr", "") for b in self.classes[name][1].bases]
        return out

    def member(self, cls, name):
        """(Klasse, Knoten) einer Methode oder eines Klassenwerts."""
        for c in self.line(cls):
            for node in self.classes[c][1].body:
                if isinstance(node, ast.FunctionDef) and node.name == name:
                    return c, node
                if isinstance(node, ast.Assign):
                    for target in node.targets:
                        pairs = zip(target.elts, node.value.elts) if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple) else [(target, node.value)]
                        for t, v in pairs:
                            if isinstance(t, ast.Name) and t.id == name:
                                return c, v
        return None, None


class Walk:
    """Spielt eine Funktion mit allem durch, was sie benutzt, und sammelt den Bedarf in self.need."""

    def __init__(self, source, world):
        self.src, self.world = source, world
        self.done, self.need, self.attrs, self.depth, self.guarded = set(), {}, {}, 0, 0
        self.optional = {n.left.value for t in source.trees.values() for n in ast.walk(t) if isinstance(n, ast.Compare)
                         and isinstance(n.left, ast.Constant) and isinstance(n.left.value, str) and isinstance(n.ops[0], (ast.In, ast.NotIn))}

    def want(self, *what):
        if what[0] == "lage" and self.guarded:
            return  # dafuer hat der Trainer einen Ersatz
        self.need.setdefault(what, self.where)

    # ---------- Funktionen
    def run(self, node, cls, module, env, outer=None):
        key = id(node), cls, tuple(sorted((k, show(v)) for k, v in env.items()))
        if key in self.done or self.depth > 40:
            return [Any]
        self.done.add(key)
        before, self.depth = getattr(self, "where", ""), self.depth + 1
        scope = {**(outer or {}), **env}
        if isinstance(node, ast.Lambda):
            out = self.value(node.body, scope, cls, module)
        else:
            self.where, out = f"{module}.py:{node.lineno} {cls + '.' if cls else ''}{node.name}", []
            for _ in range(2):  # beim zweiten Mal sind auch die spaeter gesetzten Namen bekannt
                out = self.block(node.body, scope, cls, module)
        self.where, self.depth = before, self.depth - 1
        return out or [Any]

    def bind(self, node, args, keywords, inside):
        a = node.args
        names, env = [x.arg for x in a.posonlyargs + a.args], {}
        if inside and names and names[0] in ("self", "cls"):
            names = names[1:]
        env.update({n: [Any] for n in names})
        for n, d in zip(reversed([x.arg for x in a.args]), reversed(a.defaults)):
            if isinstance(d, ast.Constant):
                env[n] = [d.value]
        env.update({n.arg: [d.value] if isinstance(d, ast.Constant) else [Any] for n, d in zip(a.kwonlyargs, a.kw_defaults)})
        env.update(zip(names, args))
        env.update({k: v for k, v in keywords.items() if k in env})
        if a.vararg:
            env[a.vararg.arg] = [Seq(args[len(names):])]
        return env

    def block(self, body, env, cls, module):
        out = []
        for node in body:
            if isinstance(node, (ast.FunctionDef,)):
                env[node.name] = [Fun(node, env, cls, module)]
                continue
            if isinstance(node, ast.Return) and node.value:
                out += self.value(node.value, env, cls, module)
                continue
            if isinstance(node, ast.Assign):
                got = self.value(node.value, env, cls, module)
                for t in node.targets:
                    self.assign(t, got, env, cls, module)
            elif isinstance(node, (ast.For,)):
                self.assign(node.target, self.parts(self.value(node.iter, env, cls, module)), env, cls, module)
            elif isinstance(node, ast.With):
                for item in node.items:
                    self.value(item.context_expr, env, cls, module)
            else:
                for child in ast.iter_child_nodes(node):
                    if isinstance(child, ast.expr):
                        self.value(child, env, cls, module)
            guard = isinstance(node, ast.Try) and any(getattr(h.type, "id", "") == "LayoutError" for h in node.handlers)
            for name in ("body", "orelse", "finalbody"):
                self.guarded += guard
                out += self.block(getattr(node, name, []) if isinstance(getattr(node, name, []), list) else [], env, cls, module)
                self.guarded -= guard
            for h in getattr(node, "handlers", []):
                out += self.block(h.body, env, cls, module)
        return out[:MANY]

    def assign(self, target, got, env, cls, module):
        if isinstance(target, ast.Name):
            old = env.get(target.id, [])
            env[target.id] = got if any(isinstance(v, Fun) for v in got) else (old + [v for v in got if v not in old])[:MANY]
        elif isinstance(target, (ast.Tuple, ast.List)):
            for i, t in enumerate(target.elts):
                part = [x for v in got for x in (v.parts[i] if isinstance(v, Seq) and i < len(v.parts) and not any(isinstance(e, ast.Starred) for e in target.elts) else [Any])]
                self.assign(t, part or [Any], env, cls, module)
        elif isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self" and cls:
            seen = self.attrs.setdefault((cls, target.attr), [])
            seen += [v for v in got if v not in seen and v is not Any][:50]
        elif not isinstance(target, ast.Starred):
            self.value(target, env, cls, module)

    # ---------- Werte
    def parts(self, values):
        """Was beim Durchlaufen herauskommt."""
        out = []
        for v in values:
            if isinstance(v, Seq):
                out += [x for p in v.parts for x in p]
            elif isinstance(v, Map):
                out += v.keys
            elif isinstance(v, Addr) and v.kind:
                out.append(Obj(v.kind))
            elif isinstance(v, str) and len(v) < 30:
                out.append(Any)
        return out[:MANY] or [Any]

    def value(self, node, env, cls, module):
        get = lambda n: self.value(n, env, cls, module)
        if node is None or isinstance(node, ast.Constant):
            return [node.value] if node else [Any]
        if isinstance(node, ast.Name):
            return env[node.id] if node.id in env else self.name(node.id, module)
        if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
            parts = []
            for e in node.elts:
                parts += [[x] for x in self.parts(get(e.value))] if isinstance(e, ast.Starred) else [get(e)]
            return [Seq(parts)]
        if isinstance(node, ast.Dict):
            keys, values = [], []
            for k, v in zip(node.keys, node.values):
                for m in ([] if k else [m for m in get(v) if isinstance(m, Map)]):
                    keys, values = keys + m.keys, values + m.values
                if k:
                    keys, values = keys + get(k), values + get(v)
            return [Map(keys, values)]
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            env, first = dict(env), node.generators[0].iter
            if isinstance(node, ast.DictComp) and isinstance(first, ast.Call) and getattr(first.func, "attr", "") == "items":  # {k: v[0] for k, v in props}
                props = [v for v in get(first.func.value) if isinstance(v, Obj) and v.kind.startswith("props:")]
                if props:
                    return props
            for g in node.generators:
                env.update(dict.fromkeys((n.id for n in ast.walk(g.target) if isinstance(n, ast.Name)), []))
                self.assign(g.target, self.parts(self.value(g.iter, env, cls, module)), env, cls, module)
                for test in g.ifs:
                    self.value(test, env, cls, module)
            if isinstance(node, ast.DictComp):
                return [Map(self.value(node.key, env, cls, module), self.value(node.value, env, cls, module))]
            return [Seq([self.value(node.elt, env, cls, module)])]
        if isinstance(node, ast.Lambda):
            fun = Fun(node, env, cls, module)
            return [fun]
        if isinstance(node, ast.IfExp):
            get(node.test)
            return get(node.body) + get(node.orelse)
        if isinstance(node, ast.BoolOp):
            return [x for v in node.values for x in get(v)][:MANY]
        if isinstance(node, ast.NamedExpr):
            got = get(node.value)
            self.assign(node.target, got, env, cls, module)
            return got
        if isinstance(node, ast.BinOp):
            a, b = get(node.left), get(node.right)
            if isinstance(node.op, ast.Add):
                texts = [self.glue((x, y)) for x, y in itertools.product(a[:60], b[:60]) if isinstance(x, (str, Mask)) or isinstance(y, (str, Mask))]
                both = [Seq(x.parts + y.parts) for x in a for y in b if isinstance(x, Seq) and isinstance(y, Seq)]
                return texts + both or [v for v in a if isinstance(v, Addr)] or [Any]
            return [v for v in a + b if isinstance(v, (Map, Seq))] or [v for v in a if isinstance(v, Addr)] or [Any]
        if isinstance(node, ast.JoinedStr):
            chunks = [get(v.value) if isinstance(v, ast.FormattedValue) else [v.value] for v in node.values]
            return [self.glue(p) for p in itertools.islice(itertools.product(*chunks), 200)]
        if isinstance(node, ast.Subscript):
            key = get(node.slice)
            out = []
            for v in get(node.value):
                if isinstance(v, Seq):
                    out += v.parts[key[0]] if len(key) == 1 and isinstance(key[0], int) and -len(v.parts) <= key[0] < len(v.parts) else [x for p in v.parts for x in p]
                    if isinstance(node.slice, ast.Slice):
                        out = [v]
                elif isinstance(v, Map):
                    out += v.values
                elif isinstance(v, Obj) and v.kind.startswith("props:"):  # ue.props(...)["Name"]
                    for k in key:
                        if isinstance(k, (str, Mask)):
                            self.want("feld", self.text(k), v.kind[6:])
                elif isinstance(v, Addr) and v.kind:
                    out.append(Obj(v.kind))
            return out[:MANY] or [Any]
        if isinstance(node, ast.Attribute):
            return self.attribute(node, env, cls, module)
        if isinstance(node, ast.Call):
            return self.call(node, env, cls, module)
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.expr):
                get(child)
        return [Any]

    def text(self, v):
        return v if isinstance(v, str) else "~" + v.pattern

    def glue(self, parts):
        if all(isinstance(p, (str, int, float)) for p in parts):
            return "".join(map(str, parts))
        return Mask("".join(p.pattern if isinstance(p, Mask) else re.escape(str(p)) if isinstance(p, (str, int)) else ".+" for p in parts))

    def name(self, name, module):
        found = self.src.top[module].get(name)
        if isinstance(found, tuple) and found[0] == "from":
            return self.name(found[2], found[1])
        if isinstance(found, tuple) and found[0] == "module":
            return [("module", found[1])]
        if isinstance(found, tuple):
            key = "value", module, name
            if key not in self.attrs:
                self.attrs[key] = [Any]
                self.attrs[key] = self.value(found[1], {}, "", module)
            return self.attrs[key]
        if isinstance(found, ast.ClassDef):
            return [("class", name)]
        return [Fun(found, {}, "", module)] if found else [Any]

    def owner(self, node, env, cls, module):
        """Welche Klasse des Trainers steht vor dem Punkt?"""
        if isinstance(node, ast.Name):
            if node.id == "self" and cls:
                return cls
            if node.id in HANDLES:
                return HANDLES[node.id]
            return next((v[1] for v in env.get(node.id) or self.name(node.id, module) if isinstance(v, tuple) and v[0] in ("class", "made")), None)
        if isinstance(node, ast.Attribute):
            made = [v[1] for v in self.attribute(node, env, cls, module) if isinstance(v, tuple) and v[0] == "made"]  # self.radar = Radar(...)
            return HANDLES.get(node.attr) or (self.owner(node.value, env, cls, module) if node.attr == "current" else made[0] if made else None)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "super" and cls:
            return (self.src.line(cls) + [None])[1]
        return None

    def attribute(self, node, env, cls, module):
        names = lambda n: n.attr if isinstance(n, ast.Attribute) else getattr(n, "id", "")
        if names(node.value) == "layout" and node.attr in KNOWN:
            self.want("lage", node.attr)
            return [Any]
        who = self.owner(node.value, env, cls, module)
        if who == "Player" and node.attr in SEEDS:
            return [Obj(SEEDS[node.attr])]
        if who:
            home, found = self.src.member(who, node.attr)
            here = who if who == cls or cls and home in self.src.line(cls) and names(node.value) in ("self", "") else who
            if isinstance(found, ast.FunctionDef):
                fun = Fun(found, {}, here, self.src.classes[home][0])
                if any(getattr(d, "id", "") == "property" for d in found.decorator_list):
                    return self.run(found, here, fun.module, {})
                return [fun]
            out = self.value(found, {}, here, self.src.classes[home][0]) if found is not None else []
            for c in self.src.line(who) + [c for c in self.src.classes if who in self.src.line(c)]:
                out = out + self.attrs.get((c, node.attr), [])
            if not out and who == "Player" and self.world:
                self.run(self.src.member("Player", "__init__")[1], "Player", "game", {"pc": [Obj(SEEDS["pc"])], "pawn": [Obj(SEEDS["pawn"])]})
                out = self.attrs.get(("Player", node.attr), [])
            return out[:MANY] or [Any]
        for v in self.value(node.value, env, cls, module):
            if isinstance(v, tuple) and v[0] == "module":
                return self.name(node.attr, v[1])
        return [Any]

    # ---------- Aufrufe
    def call(self, node, env, cls, module):
        f = node.func
        args = []
        for a in node.args:
            args += [[x] for v in self.value(a.value, env, cls, module) if isinstance(v, Seq) for x in self.parts([v])] if isinstance(a, ast.Starred) \
                else [self.value(a, env, cls, module)]
        words = {k.arg: self.value(k.value, env, cls, module) for k in node.keywords if k.arg}
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        before = f.value if isinstance(f, ast.Attribute) else None
        texts = lambda i: [v for v in (args[i] if i < len(args) else []) if isinstance(v, (str, Mask))]
        kinds = lambda i: {v.kind for v in (args[i] if i < len(args) else []) if isinstance(v, Obj) and not v.kind.startswith("props:")}
        if name in USES:
            self.want("lage", USES[name])
        last = before.attr if isinstance(before, ast.Attribute) else getattr(before, "id", "")

        if name == "off" and last == "ue" and args:
            if any(isinstance(a, ast.Starred) for a in node.args):  # ein ganzer Weg als Tupel, davon kann es mehrere geben
                tails = [[p for p in v.parts] for a in node.args if isinstance(a, ast.Starred) for v in self.value(a.value, env, cls, module) if isinstance(v, Seq)]
                fixed = [self.value(a, env, cls, module) for a in node.args[1:] if not isinstance(a, ast.Starred)]
                ways = [p for t in tails for p in itertools.product(*fixed, *t)]
            else:
                ways = itertools.islice(itertools.product(*args[1:]), MANY)
            ways = [p for p in ways if p and all(isinstance(x, (str, Mask)) for x in p)]
            out = []
            for way in ways:
                way = tuple(map(self.text, way))
                for kind in kinds(0) or {""}:
                    self.want("feld", ">".join(way), kind)
                    out.append(Addr(*self.world.goal(kind, way)))
            return out or [Any]
        if last == "ue" and name in ("ptr", "weak"):
            return [Obj(v.field) for v in args[0] if isinstance(v, Addr) and v.field] + [v for v in args[0] if isinstance(v, Addr) and v.kind] or [Any]
        if last == "ue" and name == "items":
            return [Seq([[Obj(v.kind)]]) for v in args[0] if isinstance(v, Addr) and v.kind] or [Any]
        if last == "ue" and name == "cls":
            return [Obj("cls:" + v.kind) for v in args[0] if isinstance(v, Obj)] or [Any]
        if last == "ue" and name == "props":
            return [Obj("props:" + v.kind.removeprefix("cls:")) for v in args[0] if isinstance(v, Obj)] or [Obj("props:")]
        if name in ("find_instances", "single", "live", "find_all") or name == "Radar" and args:
            wanted = self.parts(args[0]) if name == "find_all" else [v for a in (args[1:] if name == "Radar" else args[:1]) for v in a]
            found = [v for v in wanted if isinstance(v, str)]
            for v in found:
                self.want("klasse", v)
            if name != "Radar":
                return [Obj(v) for v in found] or [Any] if name == "single" else [Seq([[Obj(v)] for v in found])] if found else [Any]
        if name == "isa" and last == "ue":
            for v in texts(1):
                self.want("klasse", self.text(v))
        if name in ("find_object", "library", "size", "place") and last in ("ue", "inv"):
            for v in texts(0):
                if isinstance(v, str):
                    plain = v.removeprefix("Default__")
                    self.want("klasse", plain)
                    for way in itertools.product(*args[1:]) if name == "place" else ():
                        if all(isinstance(x, (str, Mask)) for x in way):
                            self.want("feld", ">".join(map(self.text, way)), plain)
            return [Obj(v.removeprefix("Default__")) for v in texts(0) if isinstance(v, str)] or [Any]
        if name in ("_enum", "enum") and texts(0):
            for v in texts(0):
                self.want("aufzaehlung", self.text(v))
        if name == "hidden" and last == "layout":
            for v in texts(0):
                self.want("versteckt", self.text(v))
            return [Any]
        if name == "table":
            for v in texts(0):
                self.want("tabelle", self.text(v))
        if name == "field" and len(args) == 3:
            out = []
            for t, c in itertools.product(texts(0), texts(2)):
                self.want("spalte", self.text(t), self.text(c))
                out.append(Addr(*self.world.goal("row:" + self.text(t), (self.text(c),))))
            return out or [Any]
        if last == "inv":
            used = tuple(sorted(words.keys() - {"timeout", "_static"}))
            library = name in ("static", "batch")
            for v in texts(1) if name in ("call", "static", "batch", "function") else ():
                for kind in ({x for x in texts(0) if isinstance(x, str)} if library else kinds(0)) or {""}:
                    self.want("funktion", self.text(v), kind, used)
            if name == "chain":
                for part in args:
                    for v in part:
                        if isinstance(v, Seq) and len(v.parts) == 3:
                            keys = [k for m in v.parts[2] if isinstance(m, Map) for k in m.keys if isinstance(k, str)]
                            for fn in v.parts[1]:
                                if isinstance(fn, str):
                                    self.want("funktion", fn, next((o.kind for o in v.parts[0] if isinstance(o, Obj)), ""), tuple(sorted(keys)))
            return [Any]

        if name in ("items", "values", "keys", "get", "union") and before is not None:
            maps = [v for v in self.value(before, env, cls, module) if isinstance(v, (Map, Seq))]
            if maps:
                return [Seq([[Seq([[k], [v]])] for k, v in zip(m.keys, m.values)]) if name == "items" and len(m.keys) == len(m.values) else
                        Seq([[Seq([m.keys, m.values])]]) if name == "items" else Seq([m.keys if name == "keys" else m.values]) for m in maps if isinstance(m, Map)] or maps \
                    if name != "get" else [x for m in maps if isinstance(m, Map) for x in m.values] or [Any]
        if name in ("sorted", "list", "tuple", "set", "reversed", "iter", "next", "min", "max", "dict", "frozenset") and before is None and args:
            for a in args[1:] + list(words.values()):
                self.touch(a)
            return self.parts(args[0]) if name in ("next", "min", "max") else [v for v in args[0] if isinstance(v, (Seq, Map))] or [Any]
        if name == "range" and before is None and all(len(a) == 1 and isinstance(a[0], int) for a in args) and args:
            return [Seq([[i] for i in range(*(a[0] for a in args))][:50])]
        if name == "enumerate" and args:
            return [Seq([[Seq([[Any], [x]])] for x in self.parts(args[0])])]
        if name == "zip" and args:
            return [Seq([[Seq([self.parts(a) for a in args])]])]

        goals = self.value(f, env, cls, module)
        out = []
        for v in goals:
            if isinstance(v, Fun):
                static = isinstance(v.node, ast.Lambda) or any(getattr(d, "id", "") == "staticmethod" for d in v.node.decorator_list)
                out += self.run(v.node, v.cls, v.module, self.bind(v.node, args, words, bool(v.cls) and not static), v.env)
            elif isinstance(v, tuple) and v[0] == "class":
                self.whole(v[1], args, words)
                out.append(("made", v[1]))
        for a in args + list(words.values()):
            self.touch(a)
        return out[:MANY] or [Any]

    def touch(self, values):
        """Funktionen, die nur weitergereicht werden, laufen spaeter irgendwann auch."""
        for v in values:
            if isinstance(v, Fun):
                self.run(v.node, v.cls, v.module, self.bind(v.node, [], {}, bool(v.cls)), v.env)

    def whole(self, name, args=(), words={}):
        """Alles, was eine Klasse kann."""
        for c in self.src.line(name):
            for node in self.src.classes[c][1].body:
                if isinstance(node, ast.FunctionDef) and self.src.member(name, node.name)[1] is node:
                    inside = not any(getattr(d, "id", "") == "staticmethod" for d in node.decorator_list)
                    given = (args, words) if node.name == "__init__" else ((), {})
                    self.run(node, name, self.src.classes[c][0], self.bind(node, *given, inside))


def collect(world, log=print):
    """bedarf.json als dict"""
    src, parts, switches, soft, lost = Source(), {}, {}, {}, {}

    def record(walk, key, label):
        ids, open_ = [], []
        sure = {what[:2] for what in walk.need if len(what) > 2 and what[2]}
        for what, where in sorted(walk.need.items(), key=lambda x: str(x[0])):
            if len(what) > 2 and not what[2] and what[:2] in sure:
                continue  # von demselben Namen ist die Klasse schon bekannt
            found = world.describe(what, what[1] in walk.optional)
            if found is None:
                lost.setdefault(" ".join(map(str, what)), where)
                continue
            for name, info in found.items():
                parts[name] = info
                ids.append(name)
        return {"name": label, "braucht": sorted(set(ids))}

    def walked(cls, *methods):
        walk = Walk(src, world)
        for _ in range(2):  # Werte, die eine Methode in self ablegt, kennt die andere erst beim zweiten Mal
            walk.done.clear()
            if methods:
                for m in methods:
                    home, node = src.member(cls, m)
                    walk.run(node, cls, src.classes[home][0], walk.bind(node, [], {}, True))
            else:
                walk.whole(cls)
        return walk

    base = record(walked("Game", "__init__", "find_player", "same_player"), "", "Grundlage")
    switches[""] = base
    common = set(base["braucht"])
    for name, (module, node) in sorted(src.classes.items()):
        line = src.line(name)
        _, key = src.member(name, "key")
        _, label = src.member(name, "label")
        if "Feature" in line and isinstance(key, ast.Constant) and key.value:
            got = record(walked(name), key.value, getattr(label, "value", name))
            switches[key.value] = got
    for node in src.classes["Game"][1].body:  # was die Seiten der Oberflaeche direkt aufrufen
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
            got = record(walked("Game", node.name), node.name, node.name)
            if set(got["braucht"]) - common:
                switches["game." + node.name] = got
    for name, (module, node) in sorted(src.classes.items()):
        if "Feature" not in src.line(name) and name not in ("Game", "Player", "Trainer", "App") and module not in ("trainer", "pages", "creative"):
            got = record(walked(name), name, name)
            if set(got["braucht"]) - common:
                switches[f"{module}.{name}"] = got
    for module, names in src.top.items():  # Funktionen ohne Klasse, zum Beispiel folk.people()
        for name, node in names.items() if module not in ("trainer", "pages", "creative") else ():
            if isinstance(node, ast.FunctionDef):
                walk = Walk(src, world)
                for _ in range(2):
                    walk.done.clear()
                    walk.run(node, "", module, walk.bind(node, [], {}, False))
                got = record(walk, name, name)
                if set(got["braucht"]) - common:
                    switches[f"{module}.{name}"] = got
    for got in switches.values():
        if got is not base:
            got["braucht"] = sorted(set(got["braucht"]) - common)
    number = {part: i for i, part in enumerate(sorted(parts))}  # in der Datei stehen bei den Schaltern nur die Nummern der Teile
    for got in switches.values():
        got["braucht"] = sorted(number[part] for part in got["braucht"])
    return {"stand": world.version(), "teile": dict(sorted(parts.items())), "schalter": switches}, lost


def write(data):
    """Eine Zeile je Teil und Schalter, so sieht man beim Vergleichen, was sich geaendert hat."""
    line = lambda x: json.dumps(x, ensure_ascii=False)
    group = lambda name: ",\n".join(f"{line(k)}: {line(v)}" for k, v in data[name].items())
    return f'{{"stand": {line(data["stand"])},\n"teile": {{\n{group("teile")}}},\n"schalter": {{\n{group("schalter")}}}}}\n'


if __name__ == "__main__":
    from ue_reader import UE
    ue = UE()
    data, lost = collect(diagnose.Reflection(ue))
    (HERE / "bedarf.json").write_text(write(data), encoding="utf-8")
    print(f"{len(data['schalter'])} Schalter und Funktionen, {len(data['teile'])} Teile, Stand {data['stand']}")
    print(f"Nicht im Spiel gefunden ({len(lost)}), wird nicht geprueft:")
    for what, where in sorted(lost.items()):
        print("  ", what, "|", where)
    sys.exit(0)
