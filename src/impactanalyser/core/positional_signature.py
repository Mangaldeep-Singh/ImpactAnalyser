"""Static positional callable contracts used by non-Python source adapters."""

from pydantic import BaseModel, ConfigDict

from impactanalyser.core.models import Certainty, DependencyEdge, DependencyNode


class PositionalParameter(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    optional: bool = False
    rest: bool = False
    type: str | None = None
    required_properties: tuple[str, ...] = ()


class PositionalSignature(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    parameters: tuple[PositionalParameter, ...]
    accepts_excess: bool = False

    def bounds(self) -> tuple[int, int | None]:
        required = max(
            (i for i, p in enumerate(self.parameters, 1) if not p.optional and not p.rest),
            default=0,
        )
        unlimited = self.accepts_excess or any(p.rest for p in self.parameters)
        return required, None if unlimited else len(self.parameters)


def positional_signatures(
    before: DependencyNode, after: DependencyNode
) -> tuple[PositionalSignature, PositionalSignature] | None:
    old = before.metadata.get("positional_signature")
    new = after.metadata.get("positional_signature")
    if old is None or new is None or old == new:
        return None
    return PositionalSignature.model_validate(old), PositionalSignature.model_validate(new)


_WIDENS = {
    "byte": ("short", "int", "long", "float", "double"),
    "short": ("int", "long", "float", "double"),
    "char": ("int", "long", "float", "double"),
    "int": ("long", "float", "double"),
    "long": ("float", "double"),
    "float": ("double",),
    "double": (),
    "boolean": (),
}
_BOXED = dict(
    zip(
        ("byte", "short", "char", "int", "long", "float", "double", "boolean"),
        ("Byte", "Short", "Character", "Integer", "Long", "Float", "Double", "Boolean"),
        strict=True,
    )
)


def _java_conversion(argument: str | None, parameter: str | None) -> int | None:
    if not argument or not parameter:
        return 3
    if argument == parameter:
        return 0
    if argument == "null":
        return None if parameter in _WIDENS else 3
    if argument in _WIDENS and parameter in _WIDENS:
        return 1 if parameter in _WIDENS[argument] else None
    if argument in _BOXED:
        if parameter in {f"java.lang.{_BOXED[argument]}", "java.lang.Object"}:
            return 2
        if argument not in {"boolean", "char"} and parameter == "java.lang.Number":
            return 2
        return None if parameter in {f"java.lang.{name}" for name in _BOXED.values()} else 3
    if parameter in _WIDENS:
        boxed = next((key for key, name in _BOXED.items() if argument == f"java.lang.{name}"), "")
        return 2 if boxed and (boxed == parameter or parameter in _WIDENS[boxed]) else None
    if parameter == "java.lang.Object":
        return 1
    final_types = {"java.lang.String", *(f"java.lang.{name}" for name in _BOXED.values())}
    if {argument, parameter} <= final_types:
        return None
    return 3  # Inheritance and generic bounds need a compiler or classpath.


def java_call_rank(signature: PositionalSignature, shape: dict[str, object]) -> int | None:
    count = shape.get("positional_count")
    if not isinstance(count, int):
        return 3
    minimum, maximum = signature.bounds()
    if count < minimum or (maximum is not None and count > maximum):
        return None
    types = shape.get("argument_types")
    if not isinstance(types, list) or len(types) != count:
        return 3
    ranks = []
    for index, argument in enumerate(types):
        parameter = signature.parameters[min(index, len(signature.parameters) - 1)]
        rank = _java_conversion(argument, parameter.type)
        if rank is None and parameter.rest:
            rank = _java_conversion(argument, (parameter.type or "") + "[]")
        if rank is None:
            return None
        ranks.append(rank)
    return max(ranks, default=0) + (
        4 if signature.parameters and signature.parameters[-1].rest else 0
    )


def positional_impact(
    signatures: tuple[PositionalSignature, PositionalSignature], edge: DependencyEdge
) -> Certainty | None:
    before, after = signatures
    if edge.metadata.get("java_dispatch"):
        shape = edge.metadata.get("call_shape", {})
        old_rank, new_rank = java_call_rank(before, shape), java_call_rank(after, shape)
        if old_rank is None or new_rank is not None and new_rank % 4 < 3:
            return None
        if before.bounds() != after.bounds() or (
            [p.type for p in before.parameters] != [p.type for p in after.parameters]
        ):
            return (
                Certainty.CONFIRMED if new_rank is None and old_rank % 4 < 3 else Certainty.INFERRED
            )
        return None
    old_min, old_max = before.bounds()
    new_min, new_max = after.bounds()
    narrowed = new_min > old_min or (new_max is not None and (old_max is None or new_max < old_max))
    previous_properties = [set(parameter.required_properties) for parameter in before.parameters]
    added_properties = {
        index: set(parameter.required_properties) - previous
        for index, (parameter, previous) in enumerate(
            zip(after.parameters, previous_properties, strict=False)
        )
        if set(parameter.required_properties) - previous
    }
    if not narrowed and not added_properties:
        return None
    shape = edge.metadata.get("call_shape")
    if not shape or shape.get("starred"):
        return Certainty.INFERRED
    count = shape["positional_count"]
    if count < old_min or (old_max is not None and count > old_max):
        return None
    if count < new_min:
        # JavaScript supplies undefined for missing arguments.
        return Certainty.INFERRED if after.accepts_excess else Certainty.CONFIRMED
    if new_max is not None and count > new_max:
        return Certainty.CONFIRMED
    argument_properties = shape.get("object_properties", [])
    review = False
    for index, required in added_properties.items():
        if index >= count:
            continue
        properties = argument_properties[index] if index < len(argument_properties) else None
        if properties is None:
            review = True
        elif required - set(properties):
            return Certainty.CONFIRMED
    if review:
        return Certainty.INFERRED
    return None
