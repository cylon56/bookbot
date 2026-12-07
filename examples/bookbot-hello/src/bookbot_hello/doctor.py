"""plugins.doctor calls check(root, settings) for this plugin. It returns problems as text (warnings)."""


def check(root, settings) -> list[str]:
    if root is not None and not (root / settings.notes_file).parent.is_dir():
        return [f"the folder of notes_file ({settings.notes_file}) does not exist yet: hello.note makes it"]
    return []
