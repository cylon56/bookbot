"""The manifest. bookbot imports this module only when books.yaml turns the plugin on, and a manifest must be cheap:
strings and one call, no IO, no heavy imports. Every reference is a string that bookbot imports later."""

from bookbot.api import Capabilities, Plugin

PLUGIN = Plugin(
    name="hello",  # The books.yaml key and the namespace of the operations: hello.<op>.
    api=(1, 0),  # The bookbot.api version that this plugin was built for.
    summary="A greeting and a notes file: an example plugin.",
    config="bookbot_hello.config:Settings",  # Checks books.yaml plugins.hello.config.
    ops=("bookbot_hello.ops",),  # Modules that register operations.
    capabilities=Capabilities(writes=True),  # hello.note writes a file of the repo.
    doctor="bookbot_hello.doctor:check",  # Optional: problems that plugins.doctor shows.
)
