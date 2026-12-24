"""Eine Variable, die so heißt wie ein eingebundener Programmteil, macht ihn in der ganzen Funktion unbrauchbar (Absturz erst im Lauf)."""
import importlib
import inspect
import pkgutil
import types

import aktien_radar


def test_keine_variable_verdeckt_einen_programmteil():
    schlecht = []
    for m in pkgutil.walk_packages(aktien_radar.__path__, "aktien_radar."):
        modul = importlib.import_module(m.name)
        teile = {n for n, v in vars(modul).items() if isinstance(v, types.ModuleType)}
        for name, f in inspect.getmembers(modul, inspect.isfunction):
            if f.__module__ == modul.__name__:
                eigene = set(f.__code__.co_varnames[f.__code__.co_argcount + f.__code__.co_kwonlyargcount:]) | set(f.__code__.co_cellvars)
                lokal_eingebunden = {z.split(" import ")[1].split(" as ")[-1].strip() for z in inspect.getsource(f).splitlines() if z.strip().startswith(("from ", "import ")) and " import " in z}
                schlecht += [f"{m.name}.{name}: {n}" for n in (eigene & teile) - lokal_eingebunden]
    assert not schlecht, schlecht
