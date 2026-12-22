"""CEL types and the inference rules for type parameters."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Type:
    """``kind`` is the CEL type name, or ``param`` (a type parameter, named by ``name``) or ``error``."""

    kind: str
    params: tuple["Type", ...] = ()
    name: str = ""

    def __str__(self) -> str:
        if self.kind == "param":
            return "dyn"
        if self.kind == "null_type":
            return "null"
        return f"{self.kind}({', '.join(map(str, self.params))})" if self.params else self.kind


INT, UINT, DOUBLE, BOOL = Type("int"), Type("uint"), Type("double"), Type("bool")
STRING, BYTES, NULL, DYN, ERROR = Type("string"), Type("bytes"), Type("null_type"), Type("dyn"), Type("error")
TIMESTAMP, DURATION = Type("google.protobuf.Timestamp"), Type("google.protobuf.Duration")


def list_of(item: Type) -> Type:
    return Type("list", (item,))


def map_of(key: Type, value: Type) -> Type:
    return Type("map", (key, value))


def type_of(inner: Type) -> Type:
    return Type("type", (inner,))


def param(name: str) -> Type:
    return Type("param", (), name)


def is_dynamic(t: Type) -> bool:
    return t.kind in ("dyn", "error")


def _at_least_as_general(a: Type, b: Type) -> bool:
    if a.kind in ("dyn", "param"):
        return True
    if b.kind in ("dyn", "param") or a.kind != b.kind:
        return False
    return len(a.params) == len(b.params) and all(map(_at_least_as_general, a.params, b.params))


def most_general(a: Type, b: Type) -> Type:
    return a if _at_least_as_general(a, b) else b


class Inference:
    """The types found so far for the type parameters of one expression."""

    def __init__(self) -> None:
        self.found: dict[str, Type] = {}
        self._next = 0

    def fresh(self) -> Type:
        self._next += 1
        return param(f"_{self._next}")

    def instantiate(self, types: tuple[Type, ...]) -> tuple[Type, ...]:
        """The types with every type parameter replaced by a new one."""
        names: dict[str, Type] = {}

        def rename(t: Type) -> Type:
            if t.kind == "param":
                if t.name not in names:
                    names[t.name] = self.fresh()
                return names[t.name]
            return Type(t.kind, tuple(map(rename, t.params))) if t.params else t

        return tuple(map(rename, types))

    def resolve(self, t: Type, final: bool = False) -> Type:
        """Replaces known type parameters; unknown ones become dyn when ``final``."""
        while t.kind == "param" and t.name in self.found:
            t = self.found[t.name]
        if t.kind == "param":
            return DYN if final else t
        return Type(t.kind, tuple(self.resolve(p, final) for p in t.params)) if t.params else t

    def assignable(self, given: tuple[Type, ...], wanted: tuple[Type, ...]) -> bool:
        """Whether every given type fits; what was learned is kept only if all of them do."""
        before = dict(self.found)
        if len(given) == len(wanted) and all(map(self._fits, given, wanted)):
            return True
        self.found = before
        return False

    def join(self, a: Type, b: Type) -> Type:
        """The common type of two elements of a list or map literal."""
        return most_general(self.resolve(a), self.resolve(b)) if self.assignable((a,), (b,)) else DYN

    def _refers_to(self, t: Type, name: str) -> bool:
        t = self.resolve(t)
        return t.name == name if t.kind == "param" else any(self._refers_to(p, name) for p in t.params)

    def _bind(self, parameter: Type, other: Type) -> bool:
        if parameter == other:
            return True
        known = self.found.get(parameter.name)
        if known is None:
            if self._refers_to(other, parameter.name):
                return False
            self.found[parameter.name] = other
            return True
        if known == other:
            return True
        if not self._fits(other, known):
            return False
        general = most_general(other, known)
        if not self._refers_to(general, parameter.name):
            self.found[parameter.name] = general
        return True

    def _fits(self, a: Type, b: Type) -> bool:
        if b.kind == "param":
            return self._bind(b, a)
        if a.kind == "param":
            return self._bind(a, b)
        if is_dynamic(a) or is_dynamic(b):
            return True
        if a.kind != b.kind:
            nullable = ("null_type", TIMESTAMP.kind, DURATION.kind)
            return "null_type" in (a.kind, b.kind) and a.kind in nullable and b.kind in nullable
        return a.kind == "type" or all(map(self._fits, a.params, b.params))
