from ._version import __version__

__all__ = ["__version__", "prepare_execution", "finalize_execution"]


def __getattr__(name):
    if name in {"prepare_execution", "finalize_execution"}:
        from . import middleware
        return getattr(middleware, name)
    raise AttributeError(name)
