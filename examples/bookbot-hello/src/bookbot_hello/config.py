"""The config of the plugin: books.yaml plugins.hello.config. extra="forbid", so a typo is an error that names the
key (plugins.hello.config: greetng: Extra inputs are not permitted)."""

from pydantic import BaseModel, ConfigDict, field_validator


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    greeting: str = "Hello"
    notes_file: str = "notes/hello.txt"  # From the repo root.

    @field_validator("notes_file")
    @classmethod
    def _inside(cls, value: str) -> str:
        if value.startswith("/") or ".." in value.split("/"):
            raise ValueError("notes_file is a path inside the repo")
        return value
