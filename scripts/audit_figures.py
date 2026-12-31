"""Route figure checks to the vendored nature-figure tools without project paths."""
from __future__ import annotations

import importlib
import json
import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "vendor" / "nature-skills" / "nature-figure"
COMMANDS = {
    "source": "validate_figure.py",
    "text": "audit_pdf_text.py",
    "collisions": "audit_figure_collisions.py",
    "alignment": "audit_panel_alignment.py",
    "templates": "plot_templates.py",
    "backend": "nature_figure_backend.py",
}


def activate_runtime():
    for path in (ROOT / ".figure-deps", VENDOR / "scripts"):
        if path.is_dir() and str(path) not in sys.path:
            sys.path.insert(0, str(path))


def doctor():
    activate_runtime()
    modules = {}
    required = {"matplotlib": "use", "numpy": "array", "PIL.Image": "open", "pymupdf": "open"}
    for name, attribute in required.items():
        try:
            module = importlib.import_module(name)
            if not getattr(module, "__file__", None) or not callable(getattr(module, attribute, None)):
                raise RuntimeError("Module imported without its required API; check installation and file access")
            version_module = importlib.import_module(name.split(".")[0])
            modules[name] = {"ok": True, "version": getattr(version_module, "__version__", "unknown")}
        except (ImportError, OSError, RuntimeError) as exc:
            modules[name] = {"ok": False, "error": str(exc)}
    missing = [name for name in COMMANDS.values() if not (VENDOR / "scripts" / name).is_file()]
    ok = not missing and all(value["ok"] for value in modules.values())
    print(json.dumps({"ready": ok, "modules": modules, "missing_tools": missing,
                      "scope": "Python figure runtime only; R and scientific correctness not tested"}, indent=2))
    return 0 if ok else 2


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in {"-h", "--help"}:
        print("Usage: audit_figures.py <doctor|source|text|collisions|alignment|templates|backend> [arguments]")
        print("Arguments are forwarded unchanged. Use <command> --help for its contract.")
        return 0 if args else 2
    command, *remaining = args
    if command == "doctor":
        if remaining:
            print("doctor accepts no arguments", file=sys.stderr)
            return 2
        return doctor()
    if command not in COMMANDS:
        print(f"Unknown figure command: {command}", file=sys.stderr)
        return 2
    script = VENDOR / "scripts" / COMMANDS[command]
    if not script.is_file():
        print(f"Missing integrated tool: {script.name}", file=sys.stderr)
        return 2
    activate_runtime()
    old_argv = sys.argv
    try:
        sys.argv = [str(script), *remaining]
        runpy.run_path(str(script), run_name="__main__")
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
    except (ImportError, OSError) as exc:
        print(f"Figure tool unavailable: {exc}", file=sys.stderr)
        return 2
    finally:
        sys.argv = old_argv
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
