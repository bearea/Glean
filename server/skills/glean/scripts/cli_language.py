"""Translate CLI prompts while keeping JSON and source material intact."""

import os


def label(english, chinese):
    preference = next(
        (
            os.environ[name]
            for name in ("GLEAN_CLI_LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")
            if os.getenv(name)
        ),
        "en",
    )
    return (
        chinese
        if preference.lower().replace("-", "_").split("_")[0].split(".")[0] == "zh"
        else english
    )
