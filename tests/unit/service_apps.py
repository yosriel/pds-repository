"""Carga los servicios que usan importaciones locales sin compartir sus módulos."""

from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import sys

import pytest


def load_service(service_name, *, modules=None, env=None):
    directory = Path(__file__).resolve().parents[2] / service_name
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(directory))
        for path in directory.glob("*.py"):
            patch.delitem(sys.modules, path.stem, raising=False)
        for name, module in (modules or {}).items():
            patch.setitem(sys.modules, name, module)
        for name, value in (env or {}).items():
            patch.setenv(name, value)

        spec = spec_from_file_location(f"{service_name}_app", directory / "main.py")
        module = module_from_spec(spec)
        try:
            spec.loader.exec_module(module)
        finally:
            for path in directory.glob("*.py"):
                sys.modules.pop(path.stem, None)
        return module
