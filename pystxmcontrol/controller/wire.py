"""Decode a client's request without letting it run code.

Clients send pickles, and loading a pickle can call any function in Python.  ``decode``
keeps the format, so every existing client works, but only builds plain data: numbers,
text, bytes, lists, dicts, sets, dates and numpy arrays.  Anything else is refused before
it is looked up.

To allow another type, add it to ``_ALLOWED``.  Only add types that do nothing but hold
data: whatever is listed can be called by anyone who can reach the command port.
"""

import io
import pickle

_ALLOWED = {
    "builtins": {"set", "frozenset", "complex", "bytearray", "range", "slice"},
    "collections": {"OrderedDict"},
    "datetime": {"date", "datetime", "time", "timedelta", "timezone"},
    "numpy": {"dtype", "ndarray"},
}
# Functions numpy's own pickles call, under their names in numpy 1 and 2.
_NUMPY_FUNCTIONS = {
    "multiarray": {"_reconstruct", "scalar"},
    "numeric": {"_frombuffer"},
}


class RefusedRequest(Exception):
    """The request can't be used; the message says why, for the client to read."""


class _PlainData(pickle.Unpickler):
    def find_class(self, module, name):
        if name in _ALLOWED.get(module, ()):
            return super().find_class(module, name)
        package, _, part = module.rpartition(".")
        if package in ("numpy.core", "numpy._core") and name in _NUMPY_FUNCTIONS.get(part, ()):
            import numpy
            core = "numpy._core" if hasattr(numpy, "_core") else "numpy.core"
            function = super().find_class(f"{core}.{part}", name)
            # A new wrapper each time: a pickle can also set attributes on what it gets.
            return lambda *args: function(*args)
        raise RefusedRequest(f"it contains {module}.{name}; only plain data is accepted "
                             "(numbers, text, lists, dicts, dates, numpy arrays)")

    def persistent_load(self, pid):
        raise RefusedRequest("it contains a persistent reference")


def decode(data):
    """The command dict in *data*.  Raises ``RefusedRequest``, and nothing else."""
    try:
        message = _PlainData(io.BytesIO(data)).load()
    except RefusedRequest:
        raise
    except Exception as e:                      # not a pickle, or a damaged one
        raise RefusedRequest(f"it could not be decoded ({type(e).__name__}: {e})") from e
    if not isinstance(message, dict) or not isinstance(message.get("command"), str):
        raise RefusedRequest('it is not a dict with a "command"')
    return message
