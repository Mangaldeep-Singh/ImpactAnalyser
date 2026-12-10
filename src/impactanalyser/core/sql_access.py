"""Classify static SQL mutation targets without resolving database names."""

from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from sqlglot import exp
from sqlglot.optimizer.normalize_identifiers import normalize_identifiers

DmlOperation = Literal["INSERT", "UPDATE", "DELETE", "MERGE"]
READ: dict[str, object] = {"access": "read", "operation": "SELECT"}
DML = (exp.Insert, exp.Update, exp.Delete, exp.Merge)


def _assignments(update: exp.Update) -> list[exp.Expression]:
    columns: list[exp.Expression] = []
    for assignment in update.expressions:
        if isinstance(assignment, exp.EQ):
            left = assignment.this
            targets = left.expressions if isinstance(left, exp.Tuple) else [left]
            columns.extend(column for column in targets if isinstance(column, exp.Column))
    return columns


@dataclass(frozen=True)
class Mutation:
    target: exp.Table
    columns: tuple[exp.Expression, ...]
    operation: DmlOperation
    fingerprint: str

    def access(self) -> dict[str, object]:
        return {"access": "write", "operation": self.operation, "fingerprint": self.fingerprint}


def mutation(statement: exp.Expression, dialect: str) -> Mutation | None:
    """Return explicit write destinations, leaving aliases and scope on the original tree."""
    if not isinstance(statement, DML):
        return None
    target = statement.this
    columns: list[exp.Expression] = []
    operation: DmlOperation
    if isinstance(statement, exp.Insert):
        operation = "INSERT"
        if isinstance(target, exp.Schema):
            columns = target.expressions
            target = target.this
    elif isinstance(statement, exp.Update):
        operation = "UPDATE"
        columns = _assignments(statement)
    elif isinstance(statement, exp.Delete):
        operation = "DELETE"
    elif isinstance(statement, exp.Merge):
        operation = "MERGE"
        whens = statement.args.get("whens")
        if whens:
            for when in whens.expressions:
                action = when.args.get("then")
                if isinstance(action, exp.Update):
                    columns.extend(_assignments(action))
                elif isinstance(action, exp.Insert) and isinstance(action.this, exp.Tuple):
                    columns.extend(action.this.expressions)
    else:
        return None
    if not isinstance(target, exp.Table):
        return None
    normalized = (
        normalize_identifiers(statement.copy(), dialect=dialect)
        if dialect in {"postgres", "oracle"}
        else statement
    )
    fingerprint = sha256(normalized.sql(dialect=dialect, comments=False).encode()).hexdigest()
    return Mutation(target, tuple(columns), operation, fingerprint)
