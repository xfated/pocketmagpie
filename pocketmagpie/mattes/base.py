from pocketmagpie.toolkit import Registry, Tool
from pocketmagpie.transitions.base import Window

MATTES = Registry("matte")
matte = MATTES.register


def find(name: str) -> Tool:
    return MATTES.find(name)


__all__ = ["MATTES", "Window", "find", "matte"]
