import inspect
import pkgutil
import re
from collections.abc import Callable
from importlib import import_module
from typing import Any, NamedTuple

from pydantic import create_model

from pocketmagpie.state import State, UserError

TOOL_NAME = re.compile("[a-z_]+")


class Tool(NamedTuple):
    description: str
    settings: type[State]
    make: Callable[..., str]
    examples: list[dict[str, Any]]
    version: int
    extra: dict[str, Any]


class Registry(dict[str, Tool]):
    def __init__(self, kind: str) -> None:
        super().__init__()
        self.kind = kind

    def register[F: Callable[..., str]](
        self,
        *,
        examples: list[dict[str, Any]],
        version: int = 1,
        **extra: Any,
    ) -> Callable[[F], F]:
        def add(make: F) -> F:
            name = make.__name__
            if not TOOL_NAME.fullmatch(name) or name in self:
                raise ValueError(f"{name!r} is not a new name of the form [a-z_]+")
            parameters = list(inspect.signature(make).parameters.values())[1:]
            fields: dict[str, Any] = {
                p.name: (p.annotation, ... if p.default is p.empty else p.default)
                for p in parameters
            }
            settings = create_model(name, __base__=State, **fields)
            description = " ".join((make.__doc__ or "").split())
            self[name] = Tool(description, settings, make, examples, version, extra)
            return make

        return add

    def find(self, name: str) -> Tool:
        if name not in self:
            names = ", ".join(self)
            raise UserError(f"There is no {self.kind} {name!r}. Choose from: {names}")
        return self[name]


def load_tools(package_name: str) -> None:
    package = import_module(package_name)
    for module in pkgutil.iter_modules(package.__path__):
        if module.name != "base":
            import_module(f"{package_name}.{module.name}")
