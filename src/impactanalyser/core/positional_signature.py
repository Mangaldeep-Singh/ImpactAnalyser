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


def positional_impact(
    signatures: tuple[PositionalSignature, PositionalSignature], edge: DependencyEdge
) -> Certainty | None:
    before, after = signatures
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
