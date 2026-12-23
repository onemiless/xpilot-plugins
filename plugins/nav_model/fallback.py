"""Clean-process fallback through the existing host local-stock model entry."""


def supported():
    import ast
    from importlib.util import find_spec
    from pathlib import Path
    spec = find_spec('openpilot.selfdrive.modeld.modeld')
    if spec is None or spec.origin is None:
        return False
    tree = ast.parse(Path(spec.origin).read_text())
    return any(isinstance(node, ast.FunctionDef) and node.name == 'run_with_model_source' for node in tree.body)


def main():
    from openpilot.selfdrive.modeld.modeld import run_with_model_source

    try:
        run_with_model_source(None)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
