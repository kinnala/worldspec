class SpecError(Exception):
    """One or more problems in the spec. Collects messages so users see them all at once."""

    def __init__(self, messages):
        if isinstance(messages, str):
            messages = [messages]
        self.messages = list(messages)
        super().__init__("\n".join(self.messages))


class BuildError(Exception):
    """A build step failed (download, script, bake...)."""


class Problems:
    """Accumulates spec problems and raises them together."""

    def __init__(self):
        self.items = []

    def add(self, where, message):
        self.items.append(f"{where}: {message}")

    def raise_if_any(self):
        if self.items:
            raise SpecError(self.items)
