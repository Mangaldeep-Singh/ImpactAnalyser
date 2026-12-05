"""Argument-shape binding for a statically observed Python callable."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from impactanalyser.core.models import Certainty, DependencyEdge, DependencyNode

ParameterKind = Literal[
    "positional-only", "positional-or-keyword", "var-positional", "keyword-only", "var-keyword"
]
Binding = Literal["function", "instance", "class", "static"]
_POSITIONAL = {"positional-only", "positional-or-keyword"}
_KEYWORD = {"positional-or-keyword", "keyword-only"}


class PythonParameter(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    kind: ParameterKind
    has_default: bool = False


class PythonSignature(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    binding: Binding
    parameters: tuple[PythonParameter, ...]
    has_unknown_decorator: bool = False


class _CallShape(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    positional_count: int = Field(ge=0)
    keywords: tuple[str, ...]
    starred: bool
    double_starred: bool
    bound_receiver: bool


def source_signatures(
    before: DependencyNode, after: DependencyNode
) -> tuple[PythonSignature, PythonSignature] | None:
    old = before.metadata.get("python_signature")
    new = after.metadata.get("python_signature")
    if old is None or new is None or old == new:
        return None
    return PythonSignature.model_validate(old), PythonSignature.model_validate(new)


def _positional(parameters: tuple[PythonParameter, ...]) -> list[PythonParameter]:
    return [parameter for parameter in parameters if parameter.kind in _POSITIONAL]


def _has(parameters: tuple[PythonParameter, ...], kind: ParameterKind) -> bool:
    return any(parameter.kind == kind for parameter in parameters)


def _received(signature: PythonSignature, instance: bool) -> bool:
    return signature.binding == "class" or (signature.binding == "instance" and instance)


def _public(signature: PythonSignature, instance: bool) -> tuple[PythonParameter, ...]:
    parameters = signature.parameters
    if _received(signature, instance) and parameters and parameters[0].kind in _POSITIONAL:
        return parameters[1:]
    return parameters


def _may_narrow(old: PythonSignature, new: PythonSignature, *, instance: bool) -> bool:
    """Find shape restrictions relevant when arguments cannot be statically bound."""
    before, after = _public(old, instance), _public(new, instance)
    left, right = _positional(before), _positional(after)
    if not _has(after, "var-positional") and (
        len(left) > len(right) or _has(before, "var-positional")
    ):
        return True
    old_keywords = {p.name: p for p in before if p.kind in _KEYWORD}
    new_keywords = {p.name: p for p in after if p.kind in _KEYWORD}
    if not _has(after, "var-keyword") and (
        old_keywords.keys() - new_keywords.keys() or _has(before, "var-keyword")
    ):
        return True
    for index, parameter in enumerate(right):
        if parameter.has_default:
            continue
        if index >= len(left) or left[index].has_default:
            return True
        original = left[index]
        if original.kind == "positional-or-keyword" and (
            parameter.kind == "positional-only" or parameter.name != original.name
        ):
            return True
    return any(
        not parameter.has_default and parameter.kind == "keyword-only" and (
            name not in old_keywords or old_keywords[name].has_default
            or old_keywords[name].kind != "keyword-only"
        )
        for name, parameter in new_keywords.items()
    )


def _accepts(signature: PythonSignature, shape: _CallShape, *, instance: bool) -> bool:
    parameters = signature.parameters
    positional = _positional(parameters)
    count = shape.positional_count + _received(signature, instance)
    if count > len(positional) and not _has(parameters, "var-positional"):
        return False
    supplied = {parameter.name for parameter in positional[:count]}
    keyword_names = {parameter.name for parameter in parameters if parameter.kind in _KEYWORD}
    accepts_other = _has(parameters, "var-keyword")
    if len(set(shape.keywords)) != len(shape.keywords):
        return False
    for name in shape.keywords:
        if name in keyword_names:
            if name in supplied:
                return False
            supplied.add(name)
        elif not accepts_other:
            return False
    return all(
        parameter.has_default or parameter.name in supplied
        for parameter in parameters
        if parameter.kind != "var-positional" and parameter.kind != "var-keyword"
    )


def signature_impact(
    signatures: tuple[PythonSignature, PythonSignature], edge: DependencyEdge
) -> Certainty | None:
    """Use the surviving head shape, and cap uncertainty for imports and unpacking."""
    old, new = signatures
    raw = edge.metadata.get("call_shape")
    if raw is None:
        if (
            _may_narrow(old, new, instance=False)
            or _may_narrow(old, new, instance=True)
        ):
            return Certainty.INFERRED
        return None
    shape = _CallShape.model_validate(raw)
    instance = shape.bound_receiver and edge.metadata.get("receiver_access") != "class"
    if shape.starred or shape.double_starred:
        return Certainty.INFERRED if _may_narrow(old, new, instance=instance) else None
    if not _accepts(old, shape, instance=instance) or _accepts(new, shape, instance=instance):
        return None
    if old.has_unknown_decorator or new.has_unknown_decorator:
        return Certainty.INFERRED
    return Certainty.CONFIRMED
